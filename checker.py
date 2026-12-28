"""Public subscription-file checks. No proxy engine, node probes or HTTP server."""
from __future__ import annotations
import base64, copy, hashlib, ipaddress, json, os, re, socket, threading, time
import urllib.error, urllib.parse, urllib.request, uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
import yaml
from subscription import exportable_entries

ROOT=Path(__file__).resolve().parent
DATA=Path(os.environ.get('RADAR_DATA_DIR',str(ROOT/'.run-data')))
DATA.mkdir(parents=True,exist_ok=True)
STATE_FILE=DATA/'state.json'
LOCK=threading.RLock()
CANCEL=threading.Event()
DEADLINE=time.monotonic()+12*60
RESULT_LIMIT=8
SCAN_PROJECT_LIMIT=100
SEARCH_VERSION=2
QUALITY_VERSION=2
DEFAULTS=dict(max_sources=24,budget_mb=1024,maintenance_days=7,recheck=False,interval=300)
SEEN_URLS=set()
SEEN_REPOS=set()
SEEN_NODES=set()
VERIFIED_URIS={}


HISTORICAL = [
 dict(name='Pawdroid', url='https://raw.githubusercontent.com/Pawdroid/Free-servers/main/sub', repo='pawdroid/free-servers'),
 dict(name='SSRSub', url='https://raw.githubusercontent.com/ssrsub/ssr/master/v2ray', repo='ssrsub/ssr'),
 dict(name='HiddenIO', url='https://hiddenio.com/sub/shadowsocks?format=raw&limit=12', repo=''),
 dict(name='Ruk1ng001', url='', repo='', owner_name='ruk1ng001')]

def now(): return datetime.now(timezone.utc).isoformat(timespec='seconds')

def digest(value): return hashlib.sha256(value.encode()).hexdigest()

def base_state():
    return dict(settings=DEFAULTS.copy(), tasks=[], history=copy.deepcopy(HISTORICAL),
                retained=[dict(name=n,url='') for n in ['Nodes Radar','freeSub','Free-nodes']], sources=[],
                maintenance_history={}, search_version=SEARCH_VERSION, quality_version=QUALITY_VERSION)

try: STATE=json.loads(STATE_FILE.read_text(encoding='utf-8'))
except FileNotFoundError: STATE=base_state()

def persist():
    # Called with LOCK held; readers get the last complete snapshot after a crash.
    temp = STATE_FILE.with_suffix('.tmp')
    temp.write_text(json.dumps(STATE,ensure_ascii=False,indent=2))
    temp.replace(STATE_FILE)

def update(task, **kwargs):
    with LOCK: task.update(kwargs); persist()

def log(task, message):
    print(f'[{now()}] {message}',flush=True)
    with LOCK:
        task['logs'].append(dict(time=now(),message=message))
        task['logs']=task['logs'][-500:]
        persist()

def check_cancel():
    if CANCEL.is_set(): raise InterruptedError('用户停止任务')
    if time.monotonic()>DEADLINE:raise TimeoutError('达到本次任务 12 分钟上限，保留已完成检查')

def public_host(host):
    if not host: raise ValueError('缺少主机名')
    try: addresses=socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as e: raise ValueError('无法解析主机名') from e
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('只允许公开网络主机')

def safe_url(url):
    p=urllib.parse.urlsplit(url)
    if p.scheme not in ['http','https'] or p.username or p.password or p.port not in [None,80,443]:
        raise ValueError('订阅必须为公开 HTTP(S) 地址，端口限 80/443')
    public_host(p.hostname)
    return url

class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        safe_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def request_for(url):
    host=urllib.parse.urlsplit(url).hostname
    req=urllib.request.Request(url,headers={'User-Agent':'VPN-Radar/2.0 (public-file-checker)',
                'Accept':'application/vnd.github+json' if host=='api.github.com' else '*/*'})
    token=os.environ.get('GH_READ_TOKEN','')
    if token and host=='api.github.com' and urllib.parse.urlsplit(url).scheme=='https':
        # urllib drops unredirected headers when following a redirect. Never
        # send the Actions credential to subscription providers or raw hosts.
        req.add_unredirected_header('Authorization','Bearer '+token)
    return req

def fetch(url, limit=4*1024*1024):
    check_cancel(); safe_url(url)
    req=request_for(url)
    with urllib.request.build_opener(SafeRedirect()).open(req,timeout=20) as r:
        raw=r.read(limit+1)
        if len(raw)>limit: raise ValueError('内容超过大小限制')
        return raw.decode('utf-8-sig'), dict(r.headers)

def unb64(s):
    return base64.urlsafe_b64decode(s.strip()+'='*((-len(s.strip()))%4)).decode('utf-8')

def uri_node(raw):
    """Normalize common URI fields for format checking and duplicate detection."""
    scheme=raw.split('://',1)[0].lower()
    if scheme=='vmess':
        d=json.loads(unb64(raw.split('://',1)[1]))
        n=dict(type='vmess',server=d['add'],port=int(d['port']),uuid=d['id'],alterId=int(d.get('aid') or 0),cipher=d.get('scy','auto'),udp=True)
        if d.get('tls') in ['tls','1',True]: n.update(tls=True,servername=d.get('sni') or d.get('host') or d['add'])
        network=d.get('net','tcp')
        if network=='ws': n.update(network='ws',**{'ws-opts':{'path':d.get('path') or '/', 'headers':{'Host':d.get('host') or d['add']}}})
        elif network not in ['tcp','']: raise ValueError('暂不支持此 VMess 传输')
        return n
    p=urllib.parse.urlsplit(raw); q=urllib.parse.parse_qs(p.query)
    val=lambda k,default='':q.get(k,[default])[0]
    if scheme=='ss':
        authority=raw[5:].split('#',1)[0].split('?',1)[0]
        if '@' not in authority: authority=unb64(authority)
        user,host=authority.rsplit('@',1)
        if ':' not in user: user=unb64(user)
        method,password=urllib.parse.unquote(user).split(':',1)
        hp=urllib.parse.urlsplit('ss://'+host)
        if val('plugin'): raise ValueError('SS 插件暂不支持')
        return dict(type='ss',server=hp.hostname,port=hp.port,cipher=method,password=password,udp=True)
    kinds={'vless':'vless','trojan':'trojan','hysteria2':'hysteria2','hy2':'hysteria2','tuic':'tuic'}
    if scheme not in kinds: raise ValueError('不支持的订阅协议：'+scheme)
    n=dict(type=kinds[scheme],server=p.hostname,port=p.port or 443,udp=True)
    if scheme in ['vless','tuic']: n['uuid']=urllib.parse.unquote(p.username or '')
    if scheme in ['trojan','hy2','hysteria2']: n['password']=urllib.parse.unquote(p.username or '')
    if scheme=='tuic': n['password']=urllib.parse.unquote(p.password or '')
    security=val('security','tls' if scheme!='vless' else 'none')
    if security in ['tls','reality']: n.update(tls=True,servername=val('sni',p.hostname))
    if scheme in ['trojan','hy2','hysteria2','tuic']:
        n['sni']=val('sni',p.hostname)
        n.pop('tls',None); n.pop('servername',None)
    # Never inherit insecure TLS verification flags from public subscriptions.
    if val('flow'): n['flow']=val('flow')
    if val('fp'): n['client-fingerprint']=val('fp')
    if security=='reality': n['reality-opts']={'public-key':val('pbk'),'short-id':val('sid')}
    transport=val('type','tcp')
    if transport=='ws': n.update(network='ws',**{'ws-opts':{'path':val('path','/'),'headers':{'Host':val('host',p.hostname)}}})
    elif transport=='grpc': n.update(network='grpc',**{'grpc-opts':{'grpc-service-name':val('serviceName')}})
    elif transport!='tcp': raise ValueError('暂不支持此传输：'+transport)
    if val('obfs'): n.update(obfs=val('obfs'),**{'obfs-password':val('obfs-password')})
    return n

def fingerprint(node):
    n={k:v for k,v in node.items() if k not in ['name','udp','tfo','skip-cert-verify']}
    return digest(json.dumps(n,sort_keys=True,separators=(',',':'),ensure_ascii=False))

def parse_subscription(text):
    text=text.strip()
    if '://' not in text and not re.search(r'(?m)^\s*proxies\s*:',text):
        try: text=unb64(text)
        except Exception: pass
    entries=[]; rejected=0; seen=set()
    if re.search(r'(?m)^\s*proxies\s*:',text):
        doc=yaml.safe_load(text)
        if not isinstance(doc,dict) or not isinstance(doc.get('proxies'),list): raise ValueError('无有效 proxies 列表')
        candidates=[(x,None) for x in doc['proxies'][:5000]]
        fmt='Clash YAML'
    else:
        candidates=[(None,l.strip()) for l in text.splitlines() if re.match(r'^[a-zA-Z0-9]+://',l.strip())][:5000]
        fmt='URI / Base64'
    allowed={'type','server','port','uuid','password','cipher','alterId','tls','servername','sni','network','ws-opts','grpc-opts','http-opts','h2-opts','udp','flow','client-fingerprint','reality-opts','obfs','obfs-password','alpn','congestion-controller','udp-relay-mode','disable-sni','reduce-rtt','plugin','plugin-opts'}
    for obj,uri in candidates:
        try:
            node=uri_node(uri) if uri else {k:v for k,v in obj.items() if k in allowed}
            if node['type'] not in ['ss','vmess','vless','trojan','hysteria2','tuic']: raise ValueError('不支持的协议')
            if not isinstance(node['server'],str) or not 1<=int(node['port'])<=65535: raise ValueError('无效节点')
            if node['type'] in ['vmess','vless','tuic']:
                uuid.UUID(str(node.get('uuid','')))
            if node['type'] in ['ss','trojan','hysteria2','tuic'] and not str(node.get('password','')):
                raise ValueError('缺少认证密码')
            node['port']=int(node['port']); node['skip-cert-verify']=False
            f=fingerprint(node)
            if f in seen: continue
            seen.add(f); node['name']='n-'+f[:16]
            entries.append(dict(node=node,uri=uri,fingerprint=f))
        except Exception: rejected+=1
    if not entries: raise ValueError('未解析出受支持的节点；不把格式错误或不支持协议当作已验证')
    return entries,fmt,rejected

def repo_identity(url):
    p=urllib.parse.urlsplit(url); parts=p.path.strip('/').split('/')
    if p.hostname in ['github.com','raw.githubusercontent.com'] and len(parts)>=2: return '/'.join(parts[:2]).lower()
    if p.hostname == 'gitlab.com' and '-' in parts:
        project=parts[:parts.index('-')]
        if len(project)>=2:return 'gitlab.com/'+'/'.join(project).lower()
    return ''

GITHUB_SEARCHES = (
    ('英文', 'free shadowrocket subscription'), ('简体中文', 'v2ray 免费 订阅'),
    ('俄文', 'vless подписка'), ('波斯文', 'v2ray رایگان'),
    ('西语', 'v2ray gratis'), ('英文', 'free v2ray subscription'),
)

GITLAB_SEARCHES = ('shadowrocket', 'v2ray', 'vless')

SUBSCRIPTION_WORD = re.compile(r'(?i)sub(?:scription|scribe)?|v2ray|vless|vmess|shadowrocket|shadowsocks|base64|nodes?|free|订阅|节点|подпис|اشتراک')

def interleave(groups):
    pending=deque(deque(group) for group in groups if group)
    while pending:
        group=pending.popleft()
        yield group.popleft()
        if group:pending.append(group)

def search_indexes(task, coverage):
    """Fetch bounded project indexes. Every language gets a chance before file reads."""
    cutoff=(datetime.now(timezone.utc)-timedelta(days=task['settings'].get('maintenance_days',30))).date().isoformat()
    groups=[]
    for platform in ('GitHub','GitLab'):
        status=coverage[platform]
        searches=GITHUB_SEARCHES if platform=='GitHub' else [('项目名',q) for q in GITLAB_SEARCHES]
        for language,query in searches:
            check_cancel()
            status['attempted']+=1
            if platform=='GitHub':
                params=dict(q=f'{query} fork:false archived:false pushed:>{cutoff}',sort='updated',per_page=20)
                endpoint='https://api.github.com/search/repositories?'
            else:
                params=dict(search=query,visibility='public',archived='false',order_by='last_activity_at',per_page=15)
                endpoint='https://gitlab.com/api/v4/projects?'
            try:
                result=json.loads(fetch(endpoint+urllib.parse.urlencode(params),1_000_000)[0])
                repos=result.get('items',[]) if platform=='GitHub' else result
                if not isinstance(repos,list):raise ValueError('搜索结果格式不符')
                groups.append([(platform, language, repo) for repo in repos])
                status['succeeded']+=1
                if language not in status['languages']:status['languages'].append(language)
            except InterruptedError:raise
            except Exception as e:
                status['failed']+=1
                log(task,f'{platform} {language}搜索未完成：{str(e)[:115]}')
                if isinstance(e,urllib.error.HTTPError) and e.code in (401,403,429):break
    return interleave(groups)

def project_files(platform,repo):
    """Return raw file URLs from nested paths, falling back to the GitHub root."""
    branch=urllib.parse.quote(repo.get('default_branch') or '',safe='')
    if platform=='GitHub':
        name=repo['full_name']
        if branch:
            try:
                api=f'https://api.github.com/repos/{name}/git/trees/{branch}?recursive=1'
                result=json.loads(fetch(api,2_000_000)[0])
                files=[f for f in result['tree'] if f['type']=='blob']
                raw=f'https://raw.githubusercontent.com/{name}/{branch}/'
                return [(f['path'],raw+urllib.parse.quote(f['path']),f.get('size')) for f in files]
            except InterruptedError:raise
            except (ValueError,KeyError,urllib.error.HTTPError):pass
        files=json.loads(fetch(repo['contents_url'].replace('{+path}',''))[0])
        return [(f['name'],f['download_url'],f.get('size')) for f in files if f.get('type')=='file' and f.get('download_url')]
    if not branch:return []
    api=f'https://gitlab.com/api/v4/projects/{int(repo["id"])}/repository/tree?'+urllib.parse.urlencode(
        dict(recursive='true',ref=repo['default_branch'],per_page=100))
    files=json.loads(fetch(api,1_000_000)[0])
    raw=f'https://gitlab.com/{repo["path_with_namespace"]}/-/raw/{branch}/'
    return [(f['path'],raw+urllib.parse.quote(f['path']),None) for f in files if f.get('type')=='blob']

def candidate_priority(path):
    p=urllib.parse.urlsplit(path).path.lower()
    leaf=p.rsplit('/',1)[-1]
    if leaf.startswith('readme') and '/' not in p:return 1
    if leaf.startswith(('license','changelog','requirements','constraints')) or leaf.endswith(('.yaml','.yml','.json','.zip','.py','.js','.md','.png','.html','.svg','.git','.jpg','.gif','.pdf')):return 4
    if re.search(r'shadowrocket|base64|(?:^|[._/-])(?:sub(?:scription)?|v2ray|uri)(?:$|[._/-])',p):return 0
    if SUBSCRIPTION_WORD.search(p) and leaf.endswith(('.txt','.list','.conf')):return 2
    if leaf.endswith(('.txt','.list')) or re.fullmatch(r'(?:all|latest|node\w*|eternity)',leaf):return 3
    return 4

def file_sort_key(file):
    path=file[0]
    # Daily archives often sort oldest first. Prefer dated recent files, but
    # still verify their real commit date; a filename is not maintenance proof.
    dates=re.findall(r'(20\d{2})[-_]?([01]\d)[-_]?([0-3]\d)',path)
    ordinal=0
    for year,month,day in dates:
        try:ordinal=max(ordinal,datetime(int(year),int(month),int(day)).toordinal())
        except ValueError:pass
    return (candidate_priority(path),-ordinal,path.count('/'),path)

def subscription_link(url):
    """README mentions are noisy: require a file or an explicit feed endpoint."""
    p=urllib.parse.urlsplit(url)
    parts=p.path.strip('/').split('/')
    if p.scheme!='https' or not p.hostname:return None
    if re.search(r'(?i)YOUR[_-](?:USERNAME|REPO)|example\.(?:com|org|net)',url):return None
    if p.hostname=='github.com':
        if len(parts)<5 or parts[2] not in ('blob','raw'):return None
        url='https://raw.githubusercontent.com/'+'/'.join(parts[:2]+parts[3:])
        return url if candidate_priority('/'.join(parts[4:]))<4 else None
    if p.hostname=='raw.githubusercontent.com':
        ref=file_reference(url)
        return url if ref and candidate_priority(ref['path'])<4 else None
    if p.hostname=='gitlab.com':
        ref=file_reference(url)
        return url if ref and candidate_priority(ref['path'])<4 else None
    leaf=parts[-1].lower()
    if leaf.endswith(('.txt','.list','.conf')) and candidate_priority(leaf)<4:return url
    if re.search(r'(?i)(?:^|/)(?:sub|subscribe|subscription|subscriptions)(?:/|$)',p.path):return url
    if re.fullmatch(r'v2ray|vless|vmess|shadowrocket|base64|nodes?',leaf):return url
    return None

def discover(task):
    settings=task['settings']; sources=[]; seen=set(); per_source={}; scanned=set()
    coverage={p:dict(attempted=0,succeeded=0,failed=0,languages=[],projects=0) for p in ('GitHub','GitLab')}
    with LOCK:
        history=copy.deepcopy(STATE['history']); retained=copy.deepcopy(STATE['retained']); manual=STATE['sources'][:]
    blocked_urls={h.get('url','').rstrip('/') for h in history+retained if h.get('url')}
    blocked_repos={h.get('repo') or repo_identity(h.get('url','')) for h in history+retained}
    blocked_owners={'nodesradar'}|{h['owner_name'].lower() for h in history if h.get('owner_name')}
    exclusions=STATE.get('excluded_sources',[])
    deleted_urls={s['url'] for s in exclusions};deleted_repos={s['repo'] for s in exclusions if s['repo']}
    active_urls={s['url'] for s in manual if s.get('slot')}
    # The user's own feeds win over unmarked automatic candidates: a candidate
    # that is the same URL or the same repository file as a custom feed never
    # takes an automatic slot. The one exception is a source the user marked
    # good: good-mark protection outranks custom dedup, so it is kept in the
    # automatic eight even when it duplicates a custom feed (the overlap is
    # recorded on the source and shown on its console card).
    custom_identities=set()
    for s in manual:
        if s.get('custom'):custom_identities|=source_identity_keys(s)
    automatic_identities=set()
    marks=STATE.get('source_marks',[])
    bad_identities=set();good_identities=set();bad_projects=set()
    for m in marks:
        target=bad_identities if m.get('mark')=='bad' else good_identities
        target|=source_identity_keys(m)
        if m.get('mark')=='bad':
            # Intercepted at discovery: a bad-marked project is skipped before
            # it can occupy a scan slot or enter the candidate pool at all.
            if m.get('repo'):bad_projects.add(str(m['repo']).lower())
            ref=m.get('file_ref') or file_reference(m.get('url',''))
            if ref and ref.get('project'):bad_projects.add(str(ref['project']).lower())
    def add(name,url,page,updated=None,platform='手动',publisher='',file_ref=None,slot=None,pinned=False,custom=False):
        if not url.startswith('https://') and not (platform=='手动' and url.startswith('http://')):return
        repo=repo_identity(url)
        if not pinned and (url.rstrip('/') in blocked_urls or (repo and repo in blocked_repos)): return
        if not pinned and (url.rstrip('/') in deleted_urls or (repo and repo in deleted_repos and url not in active_urls)):return
        if digest(url.rstrip('/')) in SEEN_URLS or repo and digest(repo) in SEEN_REPOS:return
        if not pinned and repo and repo.split('/')[0] in blocked_owners:return
        source_key=(url,custom)
        if source_key in seen:return
        identities=source_identity_keys(dict(url=url,file_ref=file_ref))
        if not custom and identities&custom_identities and not identities&good_identities:
            log(task,f'自动候选与自添来源重复，跳过并换源：{name}')
            return
        if not custom and identities&custom_identities and identities&good_identities:
            log(task,f'好用来源与自添来源为同一文件/镜像重复，好用保护优先保留：{name}')
        if not custom and identities&automatic_identities:return
        if not custom and not pinned and identities&bad_identities:
            log(task,f'来源已标记不好用，不进入候选池：{name}')
            return
        identity=repo or publisher or urllib.parse.urlsplit(url).hostname or name
        if not pinned and per_source.get(identity,0)>=3:return
        per_source[identity]=per_source.get(identity,0)+1
        if not custom:automatic_identities.update(identities)
        seen.add(source_key); sources.append(dict(name=name,url=url,page=page,updated=updated,repo=repo,
                                              publisher=identity,discovered_via=platform,file_ref=file_ref,slot=slot,pinned=pinned,custom=custom,mark=('good' if not custom and identities&good_identities else None)))
    for s in manual:
        add(s['name'],s['url'],s.get('page') or s['url'],s.get('updated'),
            s.get('discovered_via','手动'),s.get('publisher',''),s.get('file_ref'),s.get('slot'),s.get('pinned',False),s.get('custom',False))
    for platform,language,repo in search_indexes(task,coverage):
        check_cancel()
        if len(scanned)>=SCAN_PROJECT_LIMIT:break
        name=repo.get('full_name') if platform=='GitHub' else repo.get('path_with_namespace')
        page=repo.get('html_url') if platform=='GitHub' else repo.get('web_url')
        if not name or not page or repo.get('archived'):continue
        activity=parse_date(repo.get('pushed_at') or repo.get('last_activity_at'))
        if activity and datetime.now(timezone.utc)-activity>timedelta(days=settings.get('maintenance_days',30)):
            continue
        publisher=name.lower() if platform=='GitHub' else 'gitlab.com/'+name.lower()
        if name.lower() in bad_projects:
            log(task,f'项目已标记不好用，不进入候选池：{name}')
            continue
        if publisher in blocked_repos or publisher.split('/')[0] in blocked_owners or publisher in scanned:continue
        scanned.add(publisher)
        coverage[platform]['projects']+=1
        pushed=repo.get('pushed_at') or repo.get('last_activity_at')
        log(task,f'{platform} · {language} · 检查公开项目：{name}')
        try:
            files=sorted(project_files(platform,repo),key=file_sort_key)
            before=len(sources)
            for path,url,size in files:
                if len(sources)-before>=4:break
                priority=candidate_priority(path)
                if priority>=4 or size is not None and not 0<size<=4*1024*1024:continue
                if priority==1:
                    readme=fetch(url,1_000_000)[0]
                    for line in readme.splitlines():
                        if not SUBSCRIPTION_WORD.search(line):continue
                        for link in re.findall(r'https://[^\s<>\[\]()"\x27`]+',line):
                            link=link.rstrip('.,，。')
                            subscription=subscription_link(link)
                            if subscription:
                                add(name,subscription,page,pushed,platform,publisher)
                            if len(sources)-before>=4:break
                        if len(sources)-before>=4:break
                else:
                    ref=dict(platform=platform,project=name,ref=repo.get('default_branch'),path=path)
                    add(name,url,page,pushed,platform,publisher,ref if ref['ref'] else None)
        except InterruptedError:raise
        except Exception as e:log(task,f'{platform} 项目文件读取失败：{name} · {type(e).__name__}')
    # Give each publisher one slot before considering a second URL.
    groups={}
    for s in sources:groups.setdefault(s['publisher'],[]).append(s)
    update(task,discovery=dict(platforms=coverage,links=len(sources),publishers=len(groups),scanned_projects=len(scanned),scan_limit=SCAN_PROJECT_LIMIT))
    log(task,f'发现 {len(sources)} 个公开候选地址，来自 {len(groups)} 个发布者')
    ordered=list(interleave(groups.values()))
    if STATE.get('slot_specs'):
        ordered=sorted([s for s in sources if s.get('slot')],key=lambda s:not s.get('custom'))+[s for s in ordered if not s.get('slot')]
    automatic=[s for s in ordered if not s.get('custom')]
    # Sources the user marked good are protected: they are tried first every
    # run and new candidates never push them out of the automatic eight.
    automatic.sort(key=lambda s:s.get('mark')!='good')
    return [s for s in ordered if s.get('custom')]+automatic[:min(240,settings['max_sources']*10)]

def parse_date(value):
    if not value:return None
    try:
        stamp=datetime.fromisoformat(value.replace('Z','+00:00'))
        if stamp.tzinfo is None:return None
        return stamp.astimezone(timezone.utc)
    except (ValueError,TypeError,AttributeError):return None

def file_reference(url):
    """Infer common public raw URLs. Discovery supplies exact refs for slash branches."""
    p=urllib.parse.urlsplit(url); parts=p.path.strip('/').split('/')
    if p.hostname=='raw.githubusercontent.com' and len(parts)>=4:
        tail=parts[2:]
        if tail[:2]==['refs','heads']:tail=tail[2:]
        if len(tail)>=2:
            return dict(platform='GitHub',project='/'.join(parts[:2]),
                        ref=urllib.parse.unquote(tail[0]),path=urllib.parse.unquote('/'.join(tail[1:])))
    if p.hostname=='gitlab.com' and '-' in parts:
        i=parts.index('-')
        if i>=2 and len(parts)>i+3 and parts[i+1]=='raw':
            return dict(platform='GitLab',project='/'.join(parts[:i]),
                        ref=urllib.parse.unquote(parts[i+2]),path=urllib.parse.unquote('/'.join(parts[i+3:])))
    if p.hostname in ('cdn.jsdelivr.net','fastly.jsdelivr.net','testingcf.jsdelivr.net') and len(parts)>=4 and parts[0]=='gh':
        repo,at,ref=parts[2].partition('@')
        if at and repo and ref:
            return dict(platform='GitHub',project=parts[1]+'/'+repo,
                        ref=urllib.parse.unquote(ref),path=urllib.parse.unquote('/'.join(parts[3:])))
    if p.hostname=='github.com' and len(parts)>=5 and parts[2]=='raw':
        return dict(platform='GitHub',project='/'.join(parts[:2]),
                    ref=urllib.parse.unquote(parts[3]),path=urllib.parse.unquote('/'.join(parts[4:])))
    return None

def normalized_url_key(url):
    p=urllib.parse.urlsplit(str(url or ''))
    host=(p.hostname or '').lower()
    if ':' in host:host='['+host+']'
    if p.port and not (p.scheme.lower()=='https' and p.port==443 or p.scheme.lower()=='http' and p.port==80):
        host+=':'+str(p.port)
    return urllib.parse.urlunsplit((p.scheme.lower(),host,p.path.rstrip('/') or '/',p.query,''))

def source_identity_keys(source):
    """Identities that make two feeds the same source, regardless of mirror URL."""
    keys=set()
    url=source.get('url','')
    if url:keys.add(('url',normalized_url_key(url)))
    ref=source.get('file_ref') or file_reference(url)
    if ref:
        keys.add(('file','|'.join(str(ref.get(k,'')).lower() for k in ('platform','project','ref','path'))))
    return keys

def content_overlap_ratio(fingerprints, other):
    """Share of the smaller feed that is duplicated; 1.0 means fully contained."""
    current=set(fingerprints or []);existing=set(other or [])
    if not current or not existing:return 0.0
    return len(current&existing)/min(len(current),len(existing))

def maintenance_key(source, ref=None):
    """Stable identity for the exact feed file whose update record is checked."""
    ref=ref or source.get('file_ref') or file_reference(source.get('url',''))
    if ref:
        return '|'.join(str(ref.get(k,'')) for k in ('platform','project','ref','path'))
    return 'url|'+str(source.get('url','')).rstrip('/')


def _maintenance_record(updated_at, confirmed_at, evidence, source_url=''):
    return dict(updated_at=updated_at, confirmed_at=confirmed_at,
                evidence=evidence, source_url=source_url)


def _explicit_maintenance_date(maintenance):
    reason=str((maintenance or {}).get('reason',''))
    return ('超过' in reason and '天未更新' in reason) or '更新时间晚于当前时间' in reason


def maintenance_history_from_reports(reports):
    """Recover last confirmed file dates from published reports, newest first.

    A query-failure report has no date and must not erase an older confirmed
    date.  An explicit old/future date does stop the search for that source,
    so a later query failure cannot resurrect a feed already known to be old.
    """
    records={}; resolved=set()
    for report in reports or []:
        if not isinstance(report,dict):continue
        entries=[]
        for field in ('audit','results','slots','custom_sources'):
            values=report.get(field)
            if isinstance(values,list):entries.extend(v for v in values if isinstance(v,dict))
        for entry in entries:
            if not entry.get('url'):continue
            key=maintenance_key(entry)
            if key in resolved:continue
            maintenance=entry.get('maintenance') or {}
            updated_at=maintenance.get('updated_at')
            if parse_date(updated_at):
                confirmed_at=(maintenance.get('last_confirmed_at') or maintenance.get('confirmed_at')
                              or maintenance.get('checked_at') or report.get('finished') or report.get('created'))
                records[key]=_maintenance_record(updated_at,confirmed_at,
                                                 maintenance.get('evidence',''),entry.get('url',''))
                resolved.add(key)
            elif _explicit_maintenance_date(maintenance):
                resolved.add(key)
    return records


def maintenance_recovery_sources(reports, history, days, checked=None):
    """Slot sources filtered only by a record-query failure in the newest report."""
    if not reports:return []
    checked=checked or datetime.now(timezone.utc)
    latest=reports[0] if isinstance(reports[0],dict) else {}
    audit=[s for s in latest.get('audit',[]) if isinstance(s,dict)]
    recovered=[]
    for slot in latest.get('slots',[]) if isinstance(latest.get('slots'),list) else []:
        if not isinstance(slot,dict) or slot.get('mode')=='pinned':continue
        if slot.get('status')!='maintenance_filtered' or not slot.get('url'):continue
        maintenance=slot.get('maintenance') or {}
        if _explicit_maintenance_date(maintenance):continue
        source=next((s for s in audit if s.get('slot')==slot.get('slot') and s.get('url')==slot.get('url')),slot)
        if source.get('custom'):continue
        record=(history or {}).get(maintenance_key(source),{})
        stamp=parse_date(record.get('updated_at'))
        if stamp and timedelta(0)<=checked-stamp<=timedelta(days=days):
            recovered.append(copy.deepcopy(source))
    return recovered


def _maintenance_failure(error):
    """Classify a record-query failure without exposing credentials or URLs."""
    if isinstance(error,urllib.error.HTTPError):
        if error.code in (401,403,429):
            return 'rate_limited',f'HTTP {error.code}，更新记录接口限流或拒绝访问'
        return 'http_error',f'HTTP {error.code}'
    if isinstance(error,(TimeoutError,socket.timeout)):
        return 'network_timeout','网络超时'
    if isinstance(error,urllib.error.URLError):
        reason=getattr(error,'reason',None)
        if isinstance(reason,(TimeoutError,socket.timeout)) or 'timed out' in str(reason).lower():
            return 'network_timeout','网络超时'
        return 'network_error','网络错误'
    if isinstance(error,(socket.gaierror,ConnectionError,OSError)):
        return 'network_error','网络错误'
    message=str(error)
    if '无法解析主机名' in message:
        return 'network_error','无法解析更新记录接口主机名'
    if '没有该文件的提交记录' in message or '没有提交记录' in message:
        return 'empty_response','更新记录接口返回空结果'
    if isinstance(error,json.JSONDecodeError):
        return 'invalid_response','更新记录接口返回内容无法解析'
    if isinstance(error,ValueError):
        return 'invalid_response',message[:80] or '更新记录响应无效'
    return 'query_error',type(error).__name__


def _remember_maintenance(key, updated_at, confirmed_at, evidence, source_url=''):
    if not parse_date(updated_at):return
    with LOCK:
        history=STATE.setdefault('maintenance_history',{})
        history[key]=_maintenance_record(updated_at,confirmed_at,evidence,source_url)
        persist()


def _maintenance_fallback(result, source, key, days, checked, category, detail, cached=None):
    record={}
    with LOCK:
        record=copy.deepcopy(STATE.get('maintenance_history',{}).get(key,{}))
    if not parse_date(record.get('updated_at')) and cached and parse_date(cached.get('updated_at')):
        record=_maintenance_record(cached.get('updated_at'),cached.get('checked_at'),
                                   result.get('evidence',''),source.get('url',''))
    stamp=parse_date(record.get('updated_at'))
    result.update(query_status='failed',query_error_category=category,query_error=detail,fallback=False)
    if not stamp:
        result['reason']=f'本轮更新记录查询失败（{detail}），且没有上次确认记录，未列入候选'
        return result
    result['updated_at']=record['updated_at']
    result['last_confirmed_at']=record.get('confirmed_at')
    age=checked-stamp
    if age<timedelta(0):
        result['reason']=f'本轮更新记录查询失败（{detail}），上次确认的更新时间晚于当前时间，未列入候选'
    elif age>timedelta(days=days):
        result['reason']=(f'本轮更新记录查询失败（{detail}），上次确认的更新时间已超过 {days} 天，'
                          '未列入候选')
    else:
        result.update(recent=True,fallback=True,query_status='fallback',
                      evidence=result['evidence']+'（本轮查询失败，沿用上次确认）',
                      reason=(f'本轮更新记录查询失败（{detail}），沿用上次确认的更新时间 '
                              f'{record["updated_at"]}；节点可用性未验证'))
    return result


def maintenance_check(source, check, days, blocked=None):
    """Date evidence concerns this feed file, never the reachability of its nodes."""
    checked=datetime.now(timezone.utc)
    result=dict(recent=False,updated_at=None,checked_at=checked.isoformat(timespec='seconds'),
                window_days=days,evidence='无',reason='维护日期无法确认，未列入候选',
                query_status='failed',fallback=False)
    ref=source.get('file_ref') or file_reference(source['url'])
    key=maintenance_key(source,ref)
    if ref:
        platform=ref['platform']
        result['evidence']=platform+' 订阅文件提交记录'
        project=urllib.parse.quote(ref['project'],safe='/' if platform=='GitHub' else '')
        params={'path':ref['path'],'per_page':1}
        if platform=='GitHub':
            params['sha']=ref['ref']; endpoint=f'https://api.github.com/repos/{project}/commits?'
        else:
            params['ref_name']=ref['ref']; endpoint=f'https://gitlab.com/api/v4/projects/{project}/repository/commits?'
        url=endpoint+urllib.parse.urlencode(params)
        cache_key=digest(url)
        with LOCK:cached=copy.deepcopy(STATE.get('maintenance_cache',{}).get(cache_key,{}))
        cached_at=parse_date(cached.get('checked_at'))
        if cached_at and timedelta(0)<=checked-cached_at<timedelta(hours=1) and parse_date(cached.get('updated_at')):
            result.update(updated_at=cached.get('updated_at'),cached=True,query_status='cached',
                          last_confirmed_at=cached.get('checked_at'))
        elif blocked is not None and platform in blocked:
            detail=(blocked.get(platform) if isinstance(blocked,dict) else None) or '更新记录接口限流或拒绝访问'
            return _maintenance_fallback(result,source,key,days,checked,'rate_limited',detail,cached)
        else:
            try:
                rows=json.loads(fetch(url,256*1024)[0])
                if not isinstance(rows,list) or not rows:raise ValueError('没有该文件的提交记录')
                row=rows[0]
                if not isinstance(row,dict):raise ValueError('更新记录响应格式无效')
                updated_at=(row.get('commit',{}).get('committer',{}).get('date')
                            if platform=='GitHub' else row.get('committed_date'))
                if not parse_date(updated_at):raise ValueError('更新记录响应缺少有效日期')
                result.update(updated_at=updated_at,query_status='confirmed',
                              last_confirmed_at=result['checked_at'])
                with LOCK:
                    cache=STATE.setdefault('maintenance_cache',{})
                    cache[cache_key]=dict(updated_at=updated_at,checked_at=result['checked_at'])
                    if len(cache)>300:del cache[next(iter(cache))]
                    persist()
                _remember_maintenance(key,updated_at,result['checked_at'],result['evidence'],source.get('url',''))
            except InterruptedError:raise
            except Exception as error:
                category,detail=_maintenance_failure(error)
                if category=='rate_limited' and blocked is not None:
                    if isinstance(blocked,dict):blocked[platform]=detail
                    else:blocked.add(platform)
                return _maintenance_fallback(result,source,key,days,checked,category,detail,cached)
    else:
        result['evidence']='HTTP Last-Modified（发布者声明）'
        try:
            stamp=parsedate_to_datetime(check.get('last_modified') or '')
            if stamp.tzinfo:result['updated_at']=stamp.astimezone(timezone.utc).isoformat()
        except (ValueError,TypeError,IndexError):pass
        if parse_date(result['updated_at']):
            result.update(query_status='confirmed',last_confirmed_at=result['checked_at'])
            _remember_maintenance(key,result['updated_at'],result['checked_at'],
                                  result['evidence'],source.get('url',''))
        else:
            return _maintenance_fallback(result,source,key,days,checked,'empty_response',
                                         'HTTP Last-Modified 缺失或无效')
    stamp=parse_date(result['updated_at'])
    if not stamp:return result
    age=checked-stamp
    if age<timedelta(0):
        result['reason']='更新时间晚于当前时间，日期不可信'
    elif age>timedelta(days=days):
        result['reason']=f'订阅文件超过 {days} 天未更新，未列入候选'
    else:
        result.update(recent=True,reason=f'订阅文件有近 {days} 天更新记录；节点可用性未验证')
    return result

def subscription_snapshot(source):
    """Download and parse an intentionally public feed; never connect to nodes."""
    check = dict(started=now(), download_ok=False, parse_ok=False)
    VERIFIED_URIS.pop(source['url'],None)
    try:
        text, headers = fetch(source['url'])
        check.update(download_ok=True, bytes=len(text.encode('utf-8')))
        entries, fmt, rejected = parse_subscription(text)
        VERIFIED_URIS[source['url']]=exportable_entries(entries)
        fingerprints = sorted(entry['fingerprint'] for entry in entries)
        check.update(parse_ok=True, nodes=len(entries), unsupported=rejected,
                     exportable_nodes=len(VERIFIED_URIS[source['url']]),
                     format=fmt, content_hash=digest(text),
                     last_modified=next((v for k,v in headers.items() if k.lower()=='last-modified'),None),
                     node_online_rate=None, download_mbps=None)
    except InterruptedError:
        raise
    except Exception as error:
        check['error'] = f'{type(error).__name__}: {str(error)[:160]}'
        fingerprints = []
    check['finished'] = now()
    return check, fingerprints

def record_subscription_check(task, source, check, fingerprints):
    with LOCK:
        source['checks'].append(check)
        task['bytes'] += check.get('bytes', 0)
        if check['parse_ok']:
            source.update(total_nodes=check['nodes'], unsupported=check['unsupported'],
                          format=check['format'], fingerprints=fingerprints)
            source['shadowrocket'] = ('URI 格式可识别；iPhone 实际导入未验证'
                                      if check['format'] == 'URI / Base64'
                                      else 'Clash YAML；Shadowrocket 导入未验证')
        persist()

def subscription_results(task):
    """Return at most eight automatic feeds plus independently managed custom feeds."""
    results=[]; custom=[];custom_seen=set();automatic_seen=set()
    # Custom feeds are considered first so a duplicate automatic feed can
    # never push the user's own source out of the merged subscription. A
    # good-marked automatic feed is the exception: protection outranks custom
    # dedup, so it stays even when it is the same file as a custom feed. It
    # still cannot duplicate another automatic feed.
    for source in sorted(task['sources'],key=lambda s:not s.get('custom')):
        url=source.get('url')
        if source['status']!='content_checked' or source.get('format')!='URI / Base64':continue
        if task['settings'].get('continuous_subscription') and not VERIFIED_URIS.get(url):continue
        if task['settings'].get('maintenance_days') and not source.get('pinned') and not source.get('maintenance',{}).get('recent'):continue
        limit=task['settings'].get('automatic_source_max_nodes',task['settings'].get('preferred_source_max_nodes',200))
        if not source.get('custom') and not source.get('pinned') and (source.get('total_nodes') or 0)>limit:continue
        identities=source_identity_keys(source)
        if not url:continue
        if source.get('custom'):
            if identities&custom_seen:continue
            custom.append(source);custom_seen|=identities
        elif len(results)<RESULT_LIMIT:
            if identities&automatic_seen:continue
            if identities&custom_seen and source.get('mark')!='good':continue
            results.append(source);automatic_seen|=identities
    return sorted(results,key=lambda s:s.get('slot') or 9)+sorted(custom,key=lambda s:s['slot'])

def run_subscription_checks(task):
    """Public subscription HTTP checks only, with no proxy engine or node probes."""
    try:
        update(task, status='running', phase='搜索公开订阅；节点在线率未验证')
        candidates = sorted(discover(task),key=lambda s:not s.get('custom'))
        custom_candidates=[c for c in candidates if c.get('custom')]
        pending = []
        # Fingerprint sets of the user's own feeds and of automatic feeds
        # already selected.
        custom_contents = []
        selected_contents = []
        maintenance_blocked = {}
        # Refill budget: keep trying other candidates in the same run until
        # eight automatic feeds are selected, the candidate pool is
        # exhausted, or the time/download budget is reached.  max_sources
        # sizes the pool; it no longer stops refill after that many attempts.
        attempt_limit = max(RESULT_LIMIT, task['settings'].get('max_sources',24)*10)
        deadline = time.monotonic() + task['settings'].get('candidate_deadline_seconds',600)
        automatic_tried = 0
        stop_reason = None
        failure_counts = {}
        specs=STATE.get('slot_specs')
        pinned_slots={s['slot'] for s in specs or [] if s['mode']=='pinned'}
        automatic_limit=task['settings'].get('automatic_source_max_nodes',task['settings'].get('preferred_source_max_nodes',200))
        first_snapshots={}
        def accepted():
            return [s for s in task['sources'] if not s.get('custom') and s['status'] in ('content_checked','recheck')]
        def accept(source):
            if not source.get('custom') and len(accepted())>=RESULT_LIMIT:return False
            if specs and not source.get('custom'):
                occupied={s['slot'] for s in accepted()}
                number=source.get('slot')
                if number in occupied or not number or (number in pinned_slots and not source.get('pinned')):
                    number=next((n for n in range(1,RESULT_LIMIT+1) if n not in occupied|pinned_slots),None)
                if number is None:return False
                source['slot']=number
            source['selection_priority']='pinned' if source.get('pinned') else 'preferred'
            description=('用户固定来源' if source.get('pinned') else f'自动来源（单条不超过 {automatic_limit} 节点）')
            if task['settings'].get('recheck',False):
                source['status']='recheck'
                pending.append((source,set(source['fingerprints']),time.monotonic()+task['settings']['interval']))
            else:source.update(status='content_checked',reason=description+'；下载、解析通过，维护状态见详情；节点未实测')
            return True
        def note_failure(source):
            if source.get('custom'):return
            failure_counts[source['status']]=failure_counts.get(source['status'],0)+1
            if len(accepted())<RESULT_LIMIT:
                log(task,f'自动来源未通过，继续从候选池补位：{source["name"]} · {source.get("reason","")}')
        for candidate in candidates:
            check_cancel()
            if not candidate.get('custom') and len(accepted())>=RESULT_LIMIT:
                break
            if not candidate.get('custom') and automatic_tried >= attempt_limit:
                stop_reason='候选尝试上限'
                break
            if not candidate.get('custom') and time.monotonic() > deadline:
                stop_reason='本轮候选核对时间上限'
                log(task,'达到本轮候选核对时间上限，停止读取新候选')
                break
            if specs and not candidate.get('custom'):
                occupied={s['slot'] for s in task['sources'] if s.get('slot') and s['status'] in ('content_checked','recheck')}
                number=candidate.get('slot')
                if number in occupied:continue
                if not number:
                    number=next((n for n in range(1,9) if n not in occupied|pinned_slots),None)
                    if number is None:continue
                    candidate=dict(candidate,slot=number)
            if task['bytes'] + 4 * 1024 * 1024 > task['settings']['budget_mb'] * 1024 * 1024:
                stop_reason='下载流量上限'
                log(task, '达到本次订阅下载流量上限，停止读取新候选')
                break
            if not candidate.get('custom'):automatic_tried+=1
            source = dict(candidate, id=uuid.uuid4().hex, checks=[], rounds=[],
                          status='checking', total_nodes=0, unsupported=0,
                          node_online_rate=None, download_mbps=None,
                          shadowrocket='格式待检查；实际导入未验证',
                          v2rayn='实际导入未验证', fetched=now())
            with LOCK:
                task['sources'].append(source)
                persist()
            update(task, phase='第一次订阅核对：' + source['name'])
            if source['url'] in first_snapshots:
                check,fingerprints=copy.deepcopy(first_snapshots[source['url']])
                check.update(bytes=0,reused_snapshot=True)
            else:
                check,fingerprints=subscription_snapshot(source)
                first_snapshots[source['url']]=copy.deepcopy((check,fingerprints))
            record_subscription_check(task, source, check, fingerprints)
            if not check['parse_ok']:
                source.update(status='check_failed', reason=check.get('error', '无法解析订阅'))
                note_failure(source)
                update(task)
                continue
            if task['settings'].get('continuous_subscription') and not VERIFIED_URIS.get(source['url']):
                source.update(status='check_failed',reason='没有可汇总的受支持原生公网节点')
                note_failure(source)
                update(task)
                continue
            maintenance=maintenance_check(source,check,task['settings'].get('maintenance_days',30),maintenance_blocked)
            source['maintenance']=maintenance
            if maintenance.get('fallback'):
                log(task,f'维护记录容错保留：{source["name"]} · {maintenance["reason"]}')
            if not maintenance['recent'] and not source.get('pinned'):
                source.update(status='maintenance_filtered',reason=maintenance['reason'])
                note_failure(source)
                update(task)
                log(task,f'维护筛选未通过：{source["name"]} · {source["reason"]}')
                continue
            if source.get('custom'):
                # Record the user's own feed content first; unmarked automatic
                # candidates duplicating it are skipped and replaced, while a
                # good-marked one is kept (protection first) with an overlap
                # note naming this custom feed and the overlap figures.
                if fingerprints:custom_contents.append(
                    (source['name'],source.get('slot'),source['url'],
                     source_identity_keys(source),set(fingerprints)))
            elif not source.get('pinned'):
                # Overlap notes against every custom feed this source would
                # have been deduped against: same file/mirror identity, or
                # node overlap covering at least half of the smaller feed
                # (the dedup threshold). Ratios are recorded both ways with
                # the raw counts so the console note has no ambiguity.
                current=set(fingerprints or [])
                notes=[]
                contents_by_slot={slot:other for _,slot,_,_,other in custom_contents}
                for custom in custom_candidates:
                    custom_name,custom_slot,custom_url=custom['name'],custom.get('slot'),custom['url']
                    custom_ids=source_identity_keys(custom)
                    other=contents_by_slot.get(custom_slot,set())
                    same_file=bool(source_identity_keys(source)&custom_ids)
                    shared=len(current&other)
                    if not same_file and content_overlap_ratio(current,other)<0.5:continue
                    notes.append(dict(
                        custom_name=custom_name,custom_slot=custom_slot,
                        custom_url=custom_url,same_file=same_file,
                        overlap_nodes=shared,source_nodes=len(current),
                        custom_nodes=len(other),
                        overlap_ratio_of_source=round(shared/len(current),4) if current else 0,
                        overlap_ratio_of_custom=round(shared/len(other),4) if other else 0,
                        overlap_ratio_of_smaller=round(content_overlap_ratio(current,other),4)))
                if notes:source['custom_overlap_notes']=notes
                duplicate=None
                if fingerprints and len(set(fingerprints)&SEEN_NODES)/len(fingerprints)>=0.5:
                    duplicate='与本 GitHub 项目以前展示的节点内容重合至少 50%'
                elif notes and source.get('mark')!='good':
                    note=notes[0]
                    duplicate=(f'节点内容与自添来源「{note["custom_name"]}」重合 '
                               f'{note["overlap_ratio_of_smaller"]:.0%}（重合 {note["overlap_nodes"]} 个节点），'
                               '跳过该自动来源并换源补位')
                else:
                    for other_name,other in selected_contents:
                        ratio=content_overlap_ratio(fingerprints,other)
                        if ratio>=0.5:
                            duplicate=(f'节点内容与已选自动来源「{other_name}」重合 {ratio:.0%}，'
                                       '跳过该自动来源并换源补位')
                            break
                if duplicate:
                    source.update(status='duplicate',reason=duplicate)
                    note_failure(source)
                    update(task)
                    continue
            if not source.get('custom') and not source.get('pinned') and source['total_nodes']>automatic_limit:
                source.update(status='source_too_large',
                              reason=f'含 {source["total_nodes"]} 个节点，超过自动来源单条上限 {automatic_limit}，未列入自动来源并继续换源补位'+('；已标记好用，标记保留不自动清除' if source.get('mark')=='good' else ''))
                note_failure(source)
            else:
                if accept(source):
                    if source.get('mark')=='good' and source.get('custom_overlap_notes'):
                        details='；'.join(
                            f'与自添「{n["custom_name"]}」'
                            +('为同一文件/镜像重复，' if n['same_file'] else '')
                            +f'重合 {n["overlap_nodes"]} 个节点'
                            f'（占自添来源 {n["overlap_ratio_of_custom"]:.0%}、'
                            f'占本来源 {n["overlap_ratio_of_source"]:.0%}）'
                            for n in source['custom_overlap_notes'])
                        source['reason']+=f'；{details}，因标记好用保留（好用保护优先于自添去重）'
                    if not source.get('custom') and fingerprints:
                        selected_contents.append((source['name'],set(fingerprints)))
            update(task)
            log(task, f'订阅可下载并解析：{source["name"]}，节点在线率未验证')
        # Custom-vs-custom overlap notes for the console cards: a custom feed
        # overlapping another custom feed (same file, or at least half of the
        # smaller feed) is annotated, never deleted.
        checked_customs=[s for s in task['sources'] if s.get('custom') and s.get('fingerprints')]
        for source in checked_customs:
            current=set(source['fingerprints']);notes=[]
            for other_source in checked_customs:
                if other_source is source:continue
                other=set(other_source['fingerprints'])
                same_file=bool(source_identity_keys(source)&source_identity_keys(other_source))
                if not same_file and content_overlap_ratio(current,other)<0.5:continue
                shared=len(current&other)
                notes.append(dict(
                    custom_name=other_source['name'],custom_slot=other_source.get('slot'),
                    custom_url=other_source['url'],same_file=same_file,
                    overlap_nodes=shared,source_nodes=len(current),
                    custom_nodes=len(other),
                    overlap_ratio_of_source=round(shared/len(current),4) if current else 0,
                    overlap_ratio_of_custom=round(shared/len(other),4) if other else 0,
                    overlap_ratio_of_smaller=round(content_overlap_ratio(current,other),4)))
            if notes:source['custom_overlap_notes']=notes
        update(task)
        for source, previous, next_check in pending:
            check_cancel()
            wait = max(0, next_check - time.monotonic())
            if wait:
                update(task, status='waiting', phase='等待第二次订阅核对：' + source['name'],
                       next_round_at=datetime.fromtimestamp(time.time() + wait, timezone.utc).isoformat())
                if CANCEL.wait(wait):
                    check_cancel()
            if task['bytes'] + 4 * 1024 * 1024 > task['settings']['budget_mb'] * 1024 * 1024:
                source.update(status='check_failed', reason='触及下载流量上限，第二次核对未完成')
                update(task)
                continue
            update(task, status='running', phase='第二次订阅核对：' + source['name'], next_round_at=None)
            check, fingerprints = subscription_snapshot(source)
            record_subscription_check(task, source, check, fingerprints)
            if check['parse_ok']:
                current = set(fingerprints)
                source.update(status='content_checked', change=dict(
                    added=len(current - previous), removed=len(previous - current), time=now()),
                    reason='两次可下载并解析；节点在线率与速度未验证')
            else:
                source.update(status='check_failed', reason='第二次核对失败：' + check.get('error', '无法解析'))
            update(task)
        results=subscription_results(task)
        count=sum(not s.get('custom') for s in results)
        checked_description = '两次可读取' if task['settings'].get('recheck', False) else '可读取'
        gap=None
        if count<RESULT_LIMIT:
            labels=dict(check_failed='拉取/解析失败',maintenance_filtered='维护记录未通过',duplicate='与自添或已选来源重复',source_too_large='超过自动来源单条节点上限')
            reasons='、'.join(f'{labels.get(k,k)} {v} 条' for k,v in sorted(failure_counts.items())) or '可用候选不足'
            gap=dict(target=RESULT_LIMIT,selected=count,candidates_tried=automatic_tried,
                     candidates_available=sum(not c.get('custom') for c in candidates),
                     failures=dict(failure_counts),stop_reason=stop_reason or '候选池已用完',
                     reason=f'自动来源缺 {RESULT_LIMIT-count} 条：已尝试 {automatic_tried} 条候选（{reasons}），{stop_reason or "候选池已用完"}')
            log(task,gap['reason'])
        task['automatic_gap']=gap
        update(task, status='completed', finished=now(), next_round_at=None,
               result_limit=RESULT_LIMIT,result_ids=[source['id'] for source in results],
               phase=f'订阅核对完成：自动 {count}/{RESULT_LIMIT} 条，另有 {sum(bool(s.get("custom")) for s in results)} 条自添来源{checked_description}；维护状态见详情，节点在线率与速度未验证'
                     +(f'；{gap["reason"]}' if gap else ''))
    except InterruptedError:
        update(task, status='cancelled', finished=now(), next_round_at=None, phase='订阅核对已停止')
    except Exception as error:
        log(task, '订阅核对中断：' + str(error)[:160])
        update(task, status='blocked', finished=now(), phase='订阅核对中断：' + str(error)[:160])
