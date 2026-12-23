"""Live connectivity probe for candidate nodes before subscription merge.

TCP-based protocols (ss/vmess/vless/trojan) are tested with a real TCP
connect to the node's server:port; UDP-based protocols (hysteria2/tuic)
get a UDP datagram and must answer. Only globally routable addresses are
probed. A pass proves reachability from the machine running the probe
(GitHub Actions runner, overseas) -- it does not prove the proxy protocol
works end to end, nor that the node is reachable from the user's network.
"""
from __future__ import annotations
import base64
import concurrent.futures
import ipaddress
import json
import os
import socket
import time
from urllib.parse import unquote, urlsplit

TCP_TYPES = {'ss', 'vmess', 'vless', 'trojan'}
UDP_TYPES = {'hysteria2', 'tuic'}
SLOW_MS = 2000  # responses slower than this are labelled slow and excluded
TIMEOUT = 5.0
LOCATION_NOTE = ('实测在 GitHub Actions 运行器（境外）执行：通过只证明该机器能连到节点端口，'
                 '不证明代理协议端到端可用，也不证明在成都本地网络能连通；'
                 '本地被墙的节点可能在此通过，本地可用的节点也可能在此被剔除。')


def node_name(entry):
    raw = entry.get('uri') or ''
    try:
        if raw.lower().startswith('vmess://'):
            payload = raw.split('://', 1)[1]
            data = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
            return str(data.get('ps') or '')[:80]
        return unquote(urlsplit(raw).fragment)[:80]
    except Exception:
        return ''


def resolve_global(host, port, socktype):
    infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP if socktype == socket.SOCK_STREAM else socket.IPPROTO_UDP)
    for family, _, _, _, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if ip.is_global:
            return family, sockaddr
    raise OSError('no_global_address')


def probe_tcp(host, port, timeout=TIMEOUT):
    family, sockaddr = resolve_global(host, port, socket.SOCK_STREAM)
    start = time.monotonic()
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(sockaddr)
    return round((time.monotonic() - start) * 1000)


def probe_udp(host, port, timeout=3.0):
    family, sockaddr = resolve_global(host, port, socket.SOCK_DGRAM)
    start = time.monotonic()
    with socket.socket(family, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.connect(sockaddr)
        # QUIC long-header-ish probe; a live QUIC server answers or rejects.
        sock.send(b'\xc0' + os.urandom(1199))
        sock.recv(2048)
    return round((time.monotonic() - start) * 1000)


def probe_entry(entry, slow_ms=SLOW_MS, timeout=TIMEOUT):
    node = entry.get('node') or {}
    kind = node.get('type') or (entry.get('uri') or '').split('://')[0].lower()
    if kind == 'hy2':
        kind = 'hysteria2'
    host, port = node.get('server'), node.get('port')
    result = dict(fingerprint=entry['fingerprint'], name=node_name(entry), type=kind,
                  server=host, port=port, status='fail', ms=None, reason='')
    if not host or not port:
        result['reason'] = 'missing_server_or_port'
        return result
    last_error = ''
    for _ in range(2):  # one retry so a transient drop does not kill a node
        try:
            ms = probe_udp(host, int(port)) if kind in UDP_TYPES else probe_tcp(host, int(port), timeout)
            result['ms'] = ms
            if ms > slow_ms:
                result.update(status='slow', reason=f'response_over_{slow_ms}ms')
            else:
                result.update(status='pass', reason='')
            return result
        except socket.gaierror:
            result['reason'] = 'dns_failed'
            return result
        except (TimeoutError, socket.timeout):
            last_error = 'timeout'
        except ConnectionRefusedError:
            last_error = 'connection_refused'
        except OSError as exc:
            last_error = 'unreachable' if 'no_global_address' not in str(exc) else 'non_global_address'
            if last_error == 'non_global_address':
                break
    result['reason'] = last_error or 'unreachable'
    if kind in UDP_TYPES and result['reason'] == 'timeout':
        result['reason'] = 'udp_no_response'
    return result


def probe_snapshots(snapshots, urls, previous=None, slow_ms=SLOW_MS, workers=64, cap=2000):
    """Probe every candidate entry for the given source urls.

    Returns (filtered_snapshots, report). Only 'pass' entries stay in the
    filtered snapshots; 'slow' and 'fail' entries are recorded in the report.
    """
    previous = previous or {}
    prev_by_fp = {r['fingerprint']: r for r in previous.get('results', []) if isinstance(r, dict)}
    unique = {}
    for url in urls:
        for entry in snapshots.get(url, []):
            unique.setdefault(entry['fingerprint'], entry)
    entries = list(unique.values())[:cap]
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda e: probe_entry(e, slow_ms=slow_ms), entries))
    by_fp = {r['fingerprint']: r for r in results}
    for r in results:
        prev = prev_by_fp.get(r['fingerprint'])
        r['repeat_failure'] = bool(prev and prev.get('status') != 'pass' and r['status'] != 'pass')
        r['new_failure'] = bool(r['status'] != 'pass' and not r['repeat_failure'])
    filtered = {url: [e for e in snapshots.get(url, [])
                      if by_fp.get(e['fingerprint'], {}).get('status') == 'pass'] for url in urls}
    passed = sum(r['status'] == 'pass' for r in results)
    streak = 0 if passed else int(previous.get('empty_streak', 0)) + 1
    report = dict(
        tested=len(results), passed=passed,
        slow=sum(r['status'] == 'slow' for r in results),
        failed=sum(r['status'] == 'fail' for r in results),
        new_failures=sum(r['new_failure'] for r in results),
        repeat_failures=sum(r['repeat_failure'] for r in results),
        slow_threshold_ms=slow_ms, empty_streak=streak,
        alert=('连续 %d 次合并没有实测可用节点，请检查来源状态；未发布空订阅。' % streak) if streak >= 3 else '',
        location_note=LOCATION_NOTE,
        results=sorted(results, key=lambda r: (r['status'] != 'pass', r['ms'] is None, r['ms'] or 0)),
    )
    return filtered, report
