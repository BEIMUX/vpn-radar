"""End-to-end proxy probe for candidate nodes before subscription merge.

Each candidate is loaded into the mihomo proxy kernel with its full
configuration (protocol, credentials, TLS/Reality, transport) and must
successfully forward an HTTPS request to a fixed test URL through the
proxy. Only nodes whose request actually returns are kept. A bare TCP/UDP
port answer is NOT enough: wrong credentials, bad TLS/Reality parameters
and dead proxy services all fail here.

Mainland-China nodes (by name/region markers) are excluded before testing;
Hong Kong / Taiwan / Macau markers take priority and are kept.

The probe runs on the GitHub Actions runner (overseas): a pass proves the
node forwarded traffic from that machine, not that it is reachable from
the user's local network in Chengdu.
"""
from __future__ import annotations
import base64
import concurrent.futures
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import statistics
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlsplit

TCP_TYPES = {'ss', 'vmess', 'vless', 'trojan'}
UDP_TYPES = {'hysteria2', 'tuic'}
TEST_URL = 'https://www.gstatic.com/generate_204'
# End-to-end delay = proxy handshake + TLS to the test host + HTTP round
# trip, measured from an overseas runner. Port-connect medians were ~124ms;
# a healthy end-to-end delay is a few hundred ms. 3000ms is already a poor
# interactive node, so slower nodes are labelled slow and excluded.
SLOW_MS = 3000
DELAY_TIMEOUT_MS = 8000
LOCATION_NOTE = ('实测在 GitHub Actions 运行器（境外）执行：每个节点都用完整配置真正建立代理并转发请求到固定测试地址，'
                 '只有转发成功的才保留；通过证明该节点在境外能端到端转发，不证明在成都本地网络能连通，'
                 '本地被墙的节点可能在此通过，本地可用的节点也可能在此被剔除。'
                 '中国大陆节点按名称/地区标记在实测前剔除，香港、台湾、澳门节点保留。')

# --- region classification (name markers only; no IP geolocation) ---
_KEEP_MARKERS = ('🇭🇰', '🇹🇼', '🇲🇴', '香港', '台湾', '臺灣', '澳门', '澳門', '港台',
                 '台北', '臺北', '高雄', '台中', '臺中', '台南', '臺南', '新竹', '桃园', '桃園')
_KEEP_WORDS = ('hong kong', 'hongkong', 'taiwan', 'macau', 'macao', 'taipei', 'kaohsiung')
_KEEP_CODES = re.compile(r'(?<![A-Za-z])(?:HK|TW|MO)(?![A-Za-z])')
_MAINLAND_MARKERS = ('🇨🇳', '中国大陆', '大陆', '内地', '中国', '北京', '上海', '广州', '深圳',
                     '成都', '重庆', '天津', '武汉', '西安', '南京', '杭州', '苏州', '长沙',
                     '郑州', '东莞', '青岛', '沈阳', '大连', '厦门', '福州', '济南', '合肥',
                     '昆明', '哈尔滨', '长春', '石家庄', '太原', '南昌', '贵阳', '南宁',
                     '兰州', '乌鲁木齐', '呼和浩特', '银川', '西宁', '海口', '拉萨', '佛山',
                     '宁波', '无锡', '常州', '徐州', '唐山', '保定', '洛阳', '开封', '珠海',
                     '中山', '惠州', '汕头', '温州', '嘉兴', '绍兴', '金华', '台州', '扬州',
                     '南通', '镇江', '芜湖', '蚌埠', '淮南', '马鞍山', '安庆', '黄山', '泉州',
                     '漳州', '莆田', '三明', '南平', '龙岩', '宁德', '赣州', '九江', '景德镇',
                     '萍乡', '新余', '鹰潭', '吉安', '宜春', '抚州', '上饶', '烟台', '潍坊',
                     '济宁', '泰安', '威海', '日照', '临沂', '德州', '聊城', '滨州', '菏泽',
                     '枣庄', '东营', '淄博', '洛阳', '平顶山', '安阳', '鹤壁', '新乡', '焦作',
                     '濮阳', '许昌', '漯河', '三门峡', '南阳', '商丘', '信阳', '周口', '驻马店')
_MAINLAND_WORDS = ('mainland', 'china', 'beijing', 'shanghai', 'guangzhou', 'shenzhen',
                   'chengdu', 'chongqing', 'tianjin', 'wuhan', "xi'an", 'xian', 'nanjing',
                   'hangzhou', 'suzhou', 'changsha', 'zhengzhou', 'dongguan', 'qingdao',
                   'shenyang', 'dalian', 'xiamen', 'fuzhou', 'jinan', 'hefei', 'kunming',
                   'harbin', 'changchun', 'shijiazhuang', 'taiyuan', 'nanchang', 'guiyang',
                   'nanning', 'lanzhou', 'urumqi', 'hohhot', 'yinchuan', 'xining', 'haikou',
                   'lhasa', 'foshan', 'ningbo', 'wuxi', 'zhuhai')
_MAINLAND_CODE = re.compile(r'(?<![A-Za-z])CN(?![A-Za-z])', re.IGNORECASE)


def classify_region(name):
    """Return 'hk_tw_mo', 'mainland' or 'other' from node name markers.

    Hong Kong / Taiwan / Macau markers win over mainland markers so names
    like '中国香港' or 'China Hong Kong' are kept. Unknown regions are
    'other' and go through the end-to-end test as usual.
    """
    text = name or ''
    lower = text.lower()
    if (any(m in text for m in _KEEP_MARKERS)
            or any(re.search(r'\b' + re.escape(w) + r'\b', lower) for w in _KEEP_WORDS)
            or _KEEP_CODES.search(text)):
        return 'hk_tw_mo'
    if (any(m in text for m in _MAINLAND_MARKERS)
            or any(re.search(r'\b' + re.escape(w) + r'\b', lower) for w in _MAINLAND_WORDS)
            or _MAINLAND_CODE.search(text)):
        return 'mainland'
    return 'other'


def node_name(entry):
    if entry.get('name'):
        return str(entry['name'])[:80]
    raw = entry.get('uri') or ''
    try:
        if raw.lower().startswith('vmess://'):
            payload = raw.split('://', 1)[1]
            data = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
            return str(data.get('ps') or '')[:80]
        return unquote(urlsplit(raw).fragment)[:80]
    except Exception:
        return ''


def _allow_private():
    # Only for the CI integration test with a localhost proxy server.
    return os.environ.get('RADAR_PROBE_ALLOW_PRIVATE') == '1'


def resolve_global(host, port, socktype):
    infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP if socktype == socket.SOCK_STREAM else socket.IPPROTO_UDP)
    for family, _, _, _, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if ip.is_global or _allow_private():
            return family, sockaddr
    raise OSError('no_global_address')


# --- mihomo end-to-end tester ---
_PROXY_FIELDS = ('type', 'server', 'port', 'uuid', 'password', 'cipher', 'alterId',
                 'tls', 'servername', 'sni', 'network', 'ws-opts', 'grpc-opts',
                 'http-opts', 'h2-opts', 'udp', 'flow', 'client-fingerprint',
                 'reality-opts', 'obfs', 'obfs-password', 'alpn',
                 'congestion-controller', 'udp-relay-mode', 'disable-sni', 'reduce-rtt')


KERNEL_VERSION = 'v1.19.35'
KERNEL_ASSET = f'mihomo-linux-amd64-compatible-{KERNEL_VERSION}.gz'


def _fetch_kernel():
    """Download the pinned mihomo kernel from its official GitHub release,
    verifying the SHA-256 digest published by the GitHub API. Cached in the
    temp dir; tools/fetch_mihomo.py does the same for CI pre-install."""
    import gzip
    import hashlib
    dest = Path(tempfile.gettempdir()) / f'vpn-radar-mihomo-{KERNEL_VERSION}' / 'mihomo'
    if dest.exists() and os.access(dest, os.X_OK):
        return str(dest)
    headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'vpn-radar-probe'}
    token = os.environ.get('GH_TOKEN') or os.environ.get('GH_READ_TOKEN', '')
    if token:
        headers['Authorization'] = 'Bearer ' + token
    req = urllib.request.Request(
        f'https://api.github.com/repos/MetaCubeX/mihomo/releases/tags/{KERNEL_VERSION}',
        headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        release = json.load(resp)
    asset = next((a for a in release.get('assets', []) if a.get('name') == KERNEL_ASSET), None)
    digest = str((asset or {}).get('digest') or '')
    if not asset or not digest.startswith('sha256:'):
        raise RuntimeError('pinned mihomo release asset/digest not found; refusing unverified kernel')
    req = urllib.request.Request(asset['browser_download_url'],
                                 headers={'User-Agent': 'vpn-radar-probe'})
    with urllib.request.urlopen(req, timeout=300) as resp:
        payload = resp.read()
    if hashlib.sha256(payload).hexdigest() != digest.split(':', 1)[1]:
        raise RuntimeError('mihomo kernel sha256 mismatch; refusing to run it')
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix('.tmp')
    tmp.write_bytes(gzip.decompress(payload))
    tmp.chmod(0o755)
    tmp.replace(dest)
    return str(dest)


def mihomo_binary():
    return os.environ.get('MIHOMO_BIN') or shutil.which('mihomo') or _fetch_kernel()


def build_proxy(entry):
    """Convert a candidate entry to a mihomo proxy dict, or raise ValueError
    with a stable failure reason. Server hostnames are pinned to a resolved
    global IP so the kernel cannot be redirected to private addresses;
    TLS server name / SNI keep the original hostname."""
    node = entry.get('node') or {}
    kind = node.get('type') or (entry.get('uri') or '').split('://')[0].lower()
    if kind == 'hy2':
        kind = 'hysteria2'
    if node.get('plugin'):
        raise ValueError('unsupported_plugin')
    host, port = node.get('server'), node.get('port')
    if not host or not port:
        raise ValueError('missing_server_or_port')
    proxy = {k: node[k] for k in _PROXY_FIELDS if k in node and node[k] not in (None, '')}
    proxy['type'] = kind
    proxy['port'] = int(port)
    proxy['name'] = 'n' + entry['fingerprint'][:20]
    proxy['skip-cert-verify'] = False
    proxy['udp'] = True
    try:
        ipaddress.ip_address(str(host))
        return proxy
    except ValueError:
        pass
    socktype = socket.SOCK_DGRAM if kind in UDP_TYPES else socket.SOCK_STREAM
    try:
        _, sockaddr = resolve_global(str(host), int(port), socktype)
    except socket.gaierror:
        raise ValueError('dns_failed')
    except OSError:
        raise ValueError('non_global_address')
    if proxy.get('tls') and not proxy.get('servername'):
        proxy['servername'] = str(host)
    if kind in ('trojan', 'hysteria2', 'tuic') and not proxy.get('sni'):
        proxy['sni'] = str(host)
    proxy['server'] = sockaddr[0]
    return proxy


def _base_config(proxies, controller_port=None, secret=''):
    config = {
        'mixed-port': 0, 'port': 0, 'socks-port': 0,
        'allow-lan': False, 'mode': 'global', 'log-level': 'silent',
        'ipv6': False, 'geodata-mode': False, 'geo-auto-update': False,
        'dns': {'enable': False},
        'proxies': proxies,
        'rules': ['MATCH,DIRECT'],
    }
    if controller_port:
        config['external-controller'] = f'127.0.0.1:{controller_port}'
        config['secret'] = secret
    return config


def _write_yaml(path, data):
    import yaml
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')


def _validate_proxy(binary, workdir, proxy):
    """Ask mihomo to load a config with only this proxy; isolates bad
    configs so one broken node cannot kill the whole round."""
    cfg = workdir / f"check-{proxy['name']}.yaml"
    _write_yaml(cfg, _base_config([proxy]))
    env = dict(os.environ, HOME=str(workdir))
    try:
        proc = subprocess.run([binary, '-t', '-d', str(workdir), '-f', str(cfg)],
                              capture_output=True, text=True, timeout=15, env=env)
    except subprocess.TimeoutExpired:
        return 'config_invalid'
    return '' if proc.returncode == 0 else 'config_invalid'


def classify_error(message):
    text = (message or '').lower()
    if 'reality' in text:
        return 'reality_failed'
    if 'certificate' in text or 'tls' in text or 'handshake' in text:
        return 'tls_handshake_failed'
    if 'auth' in text or 'password' in text or 'uuid' in text or 'invalid' in text:
        return 'auth_or_config_invalid'
    if 'connection refused' in text:
        return 'connection_refused'
    if 'no such host' in text or 'dns' in text or 'resolve' in text:
        return 'dns_failed'
    if 'timeout' in text or 'deadline' in text:
        return 'e2e_timeout'
    if 'eof' in text or 'reset' in text or 'broken pipe' in text or 'closed' in text:
        return 'connection_closed'
    if '502' in text or '503' in text or 'bad gateway' in text or 'gateway' in text:
        return 'proxy_gateway_error'
    return 'e2e_failed'


def _delay_request(port, secret, proxy_name, timeout_ms):
    query = urllib.parse.urlencode({'url': TEST_URL, 'timeout': timeout_ms})
    url = f"http://127.0.0.1:{port}/proxies/{urllib.parse.quote(proxy_name, safe='')}/delay?{query}"
    req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + secret})
    try:
        with urllib.request.urlopen(req, timeout=timeout_ms / 1000 + 10) as resp:
            data = json.loads(resp.read().decode('utf-8', 'replace'))
        delay = data.get('delay')
        if isinstance(delay, (int, float)) and delay >= 0:
            return int(delay), ''
        return None, classify_error(str(data.get('message') or ''))
    except urllib.error.HTTPError as exc:
        try:
            data = json.loads(exc.read().decode('utf-8', 'replace'))
            return None, classify_error(str(data.get('message') or ''))
        except Exception:
            return None, 'e2e_failed'
    except Exception as exc:  # controller unreachable etc.
        return None, classify_error(str(exc))


def e2e_test(entries, workers=48):
    """Run the real proxy test. Returns {fingerprint: (ms_or_None, reason)}.

    Raises RuntimeError if the kernel is unavailable or fails to start, so
    the caller publishes nothing rather than untested nodes.
    """
    try:
        binary = mihomo_binary()
    except Exception as exc:
        raise RuntimeError(f'mihomo kernel unavailable ({exc}); refusing to publish untested nodes')
    outcomes = {}
    proxies = {}
    for entry in entries:
        try:
            proxies[entry['fingerprint']] = build_proxy(entry)
        except ValueError as exc:
            outcomes[entry['fingerprint']] = (None, str(exc))
    if not proxies:
        return outcomes
    with tempfile.TemporaryDirectory(prefix='radar-e2e-') as folder:
        workdir = Path(folder)
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            checks = dict(zip(proxies, pool.map(
                lambda p: _validate_proxy(binary, workdir, p), proxies.values())))
        valid = {}
        for fp, proxy in proxies.items():
            if checks[fp]:
                outcomes[fp] = (None, checks[fp])
            else:
                valid[fp] = proxy
        if not valid:
            return outcomes
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            controller_port = sock.getsockname()[1]
        secret = secrets.token_urlsafe(24)
        cfg = workdir / 'config.yaml'
        _write_yaml(cfg, _base_config(list(valid.values()), controller_port, secret))
        env = dict(os.environ, HOME=str(workdir))
        proc = subprocess.Popen([binary, '-d', str(workdir), '-f', str(cfg)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        try:
            deadline = time.monotonic() + 20
            while True:
                if proc.poll() is not None:
                    raise RuntimeError('mihomo kernel exited during startup')
                try:
                    req = urllib.request.Request(
                        f'http://127.0.0.1:{controller_port}/version',
                        headers={'Authorization': 'Bearer ' + secret})
                    with urllib.request.urlopen(req, timeout=2) as resp:
                        if resp.status == 200:
                            break
                except Exception:
                    if time.monotonic() > deadline:
                        raise RuntimeError('mihomo controller did not become ready')
                    time.sleep(0.2)

            def test_one(item):
                fp, proxy = item
                ms, reason = _delay_request(controller_port, secret, proxy['name'], DELAY_TIMEOUT_MS)
                if ms is None and reason in ('e2e_timeout', 'connection_closed'):
                    ms, reason = _delay_request(controller_port, secret, proxy['name'], DELAY_TIMEOUT_MS)
                return fp, (ms, reason)

            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                outcomes.update(dict(pool.map(test_one, valid.items())))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    return outcomes


def _port_reachable(entry):
    """Diagnostic only: can we still reach server:port? Used to split e2e
    failures into 'port open but proxy failed' (credentials/protocol/
    forwarding) vs 'unreachable'. Never a pass criterion."""
    node = entry.get('node') or {}
    kind = node.get('type') or ''
    if kind == 'hy2':
        kind = 'hysteria2'
    host, port = node.get('server'), node.get('port')
    if not host or not port:
        return False
    socktype = socket.SOCK_DGRAM if kind in UDP_TYPES else socket.SOCK_STREAM
    try:
        family, sockaddr = resolve_global(str(host), int(port), socktype)
        with socket.socket(family, socktype) as sock:
            sock.settimeout(3.0)
            sock.connect(sockaddr)
            if socktype == socket.SOCK_DGRAM:
                sock.send(b'\xc0' + os.urandom(1199))
                sock.recv(2048)
        return True
    except Exception:
        return False


def probe_snapshots(snapshots, urls, previous=None, slow_ms=SLOW_MS, workers=48,
                    cap=800, e2e_tester=None):
    """Filter candidate snapshots to end-to-end verified nodes.

    Returns (filtered_snapshots, report). Mainland-China nodes are excluded
    by name markers before testing; only nodes that actually forwarded a
    request to TEST_URL within slow_ms stay in the filtered snapshots.
    """
    previous = previous or {}
    prev_by_fp = {r['fingerprint']: r for r in previous.get('results', []) if isinstance(r, dict)}
    unique = {}
    for url in urls:
        for entry in snapshots.get(url, []):
            unique.setdefault(entry['fingerprint'], entry)
    entries = sorted(unique.values(), key=lambda e: e['fingerprint'])[:cap]
    results = []
    to_test = []
    for entry in entries:
        node = entry.get('node') or {}
        kind = node.get('type') or (entry.get('uri') or '').split('://')[0].lower()
        if kind == 'hy2':
            kind = 'hysteria2'
        name = node_name(entry)
        region = classify_region(name)
        result = dict(fingerprint=entry['fingerprint'], name=name, type=kind,
                      server=node.get('server'), port=node.get('port'),
                      region=region, status='fail', ms=None, reason='')
        results.append(result)
        if region == 'mainland':
            result.update(status='excluded_region', reason='mainland_china_node')
        else:
            to_test.append(entry)
    outcomes = (e2e_tester or e2e_test)(to_test, workers=workers) if to_test else {}
    if e2e_tester is None:
        generic = [e for e in to_test
                   if outcomes.get(e['fingerprint'], (None, ''))[0] is None
                   and outcomes.get(e['fingerprint'], (None, ''))[1]
                   in ('e2e_failed', 'e2e_timeout', 'connection_closed')]
        if generic:
            with concurrent.futures.ThreadPoolExecutor(max_workers=64) as pool:
                reachable = dict(zip((e['fingerprint'] for e in generic),
                                     pool.map(_port_reachable, generic)))
            for e in generic:
                fp = e['fingerprint']
                outcomes[fp] = (None, 'port_open_but_proxy_failed' if reachable[fp]
                                else 'unreachable')
    for result in results:
        if result['status'] == 'excluded_region':
            continue
        ms, reason = outcomes.get(result['fingerprint'], (None, 'e2e_failed'))
        result['ms'] = ms
        if ms is None:
            result.update(status='fail', reason=reason or 'e2e_failed')
        elif ms > slow_ms:
            result.update(status='slow', reason=f'e2e_delay_over_{slow_ms}ms')
        else:
            result.update(status='pass', reason='')
    by_fp = {r['fingerprint']: r for r in results}
    for r in results:
        prev = prev_by_fp.get(r['fingerprint'])
        failed_now = r['status'] in ('fail', 'slow')
        r['repeat_failure'] = bool(prev and prev.get('status') in ('fail', 'slow') and failed_now)
        r['new_failure'] = bool(failed_now and not r['repeat_failure'])
    filtered = {url: [e for e in snapshots.get(url, [])
                      if by_fp.get(e['fingerprint'], {}).get('status') == 'pass'] for url in urls}
    passed_ms = [r['ms'] for r in results if r['status'] == 'pass']
    passed = len(passed_ms)
    streak = 0 if passed else int(previous.get('empty_streak', 0)) + 1
    report = dict(
        method='e2e_proxy_forward', kernel=os.environ.get('MIHOMO_VERSION', 'mihomo ' + KERNEL_VERSION),
        test_url=TEST_URL, candidates=len(results),
        tested=sum(r['status'] != 'excluded_region' for r in results),
        passed=passed,
        slow=sum(r['status'] == 'slow' for r in results),
        failed=sum(r['status'] == 'fail' for r in results),
        excluded_mainland=sum(r['status'] == 'excluded_region' for r in results),
        hk_tw_mo_candidates=sum(r['region'] == 'hk_tw_mo' for r in results),
        hk_tw_mo_passed=sum(r['region'] == 'hk_tw_mo' and r['status'] == 'pass' for r in results),
        median_ms=round(statistics.median(passed_ms)) if passed_ms else None,
        failure_reasons=dict(Counter(r['reason'] for r in results
                                     if r['status'] in ('fail', 'slow')).most_common()),
        new_failures=sum(r['new_failure'] for r in results),
        repeat_failures=sum(r['repeat_failure'] for r in results),
        slow_threshold_ms=slow_ms, empty_streak=streak,
        alert=('连续 %d 次合并没有实测可用节点，请检查来源状态；未发布空订阅。' % streak) if streak >= 3 else '',
        location_note=LOCATION_NOTE,
        results=sorted(results, key=lambda r: (r['status'] != 'pass', r['ms'] is None, r['ms'] or 0)),
    )
    return filtered, report
