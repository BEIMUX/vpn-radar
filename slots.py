"""Eight stable subscription slots and explicit user exclusions."""
from __future__ import annotations
import copy
from urllib.parse import urlsplit,urlunsplit

CIRCLES='①②③④⑤⑥⑦⑧'

def url_key(value):
    p=urlsplit(value);host=(p.hostname or '').lower()
    if ':' in host:host='['+host+']'
    port=p.port
    if port and not (p.scheme.lower()=='https' and port==443 or p.scheme.lower()=='http' and port==80):host+=':'+str(port)
    return urlunsplit((p.scheme.lower(),host,p.path or '/',p.query,''))

def circle(number):
    if 1<=number<=20:return chr(0x2460+number-1)
    if 21<=number<=35:return chr(0x3251+number-21)
    if 36<=number<=50:return chr(0x32b1+number-36)
    raise ValueError('来源编号须为 1–50')

def custom_for(config):
    values=config.get('custom_sources',[])
    if not isinstance(values,list) or len(values)>42:raise ValueError('自添来源最多 42 条')
    result=[];numbers=set();urls=set()
    for i,value in enumerate(values,9):
        number=value.get('slot',i)
        if isinstance(number,bool) or not isinstance(number,int) or not 9<=number<=50 or number in numbers:
            raise ValueError('自添来源编号须为不重复的 9–50')
        url=public_url(value['url'])
        numbers.add(number);urls.add(url)
        result.append(dict(slot=number,url=url,name=str(value.get('name') or f'我的来源{circle(number)}')[:100],
                           custom=True,pinned=True,mode='pinned'))
    return sorted(result,key=lambda s:s['slot'])


def public_url(value):
    if not isinstance(value,str):raise ValueError('订阅地址必须为文字')
    p=urlsplit(value)
    if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or p.port not in (None,80,443):
        raise ValueError('订阅必须为公开 HTTP(S) 地址，端口限 80/443')
    if len(value)>4096 or any(ord(c)<32 for c in value):raise ValueError('订阅地址无效')
    return value


def specs_for(config):
    values=config.get('slots')
    if values is None:return None
    if not isinstance(values,list) or len(values)!=8:raise ValueError('必须保留八个订阅槽位')
    result=[];seen=set()
    for i,value in enumerate(values,1):
        if not isinstance(value,dict) or value.get('mode','auto') not in ('auto','pinned'):
            raise ValueError('槽位模式应为 auto 或 pinned')
        item=dict(slot=i,mode=value.get('mode','auto'),url=value.get('url',''),name=str(value.get('name',''))[:100])
        if item['url']:
            public_url(item['url'])
            if item['url'] in seen:raise ValueError('八个槽位不能填写相同订阅地址')
            seen.add(item['url'])
        elif item['mode']=='pinned':raise ValueError('手动固定的订阅不能为空')
        result.append(item)
    return result


def exclusions_for(config):
    values=config.get('excluded_sources',[])
    if not isinstance(values,list) or len(values)>1000:raise ValueError('删除排除记录最多 1000 条')
    result=[]
    for value in values:
        public_url(value['url'])
        result.append(dict(url=value['url'].rstrip('/'),repo=str(value.get('repo','')).lower()))
    return result


def seed_sources(specs, pool, excluded):
    by_slot={s.get('slot',i):s for i,s in enumerate(pool,1)}
    blocked={e['url'] for e in excluded}
    pinned_urls={s['url'] for s in specs if s['mode']=='pinned'}
    result=[]
    for spec in specs:
        prior=by_slot.get(spec['slot'],{})
        url=spec['url'] if spec['mode']=='pinned' else prior.get('url') or spec['url']
        if not url:continue
        if spec['mode']=='auto' and (url.rstrip('/') in blocked or url in pinned_urls):continue
        source=copy.deepcopy(prior) if prior.get('url')==url else {}
        source.update(slot=spec['slot'],pinned=spec['mode']=='pinned',url=url)
        source['name']=(spec['name'] if source['pinned'] else source.get('name') or spec['name']) or f'订阅{CIRCLES[spec["slot"]-1]}'
        result.append(source)
    return result


def report_slots(specs, task, selected):
    result=[]
    for spec in specs:
        number=spec['slot']
        source=next((s for s in selected if s.get('slot')==number),None)
        attempt=next((s for s in task['sources'] if s.get('slot')==number),{})
        value=source or attempt
        item={k:copy.deepcopy(value[k]) for k in ('id','name','url','repo','reason','maintenance','checks','format','total_nodes','fetched','shadowrocket','v2rayn','selection_priority','mark','custom_overlap_notes') if k in value}
        item.update(slot=number,mode=spec['mode'],status=value.get('status','empty'))
        if spec['mode']=='pinned':item.update(url=spec['url'],name=spec['name'] or item.get('name','手动订阅'))
        item.setdefault('url','');item.setdefault('name',f'订阅{CIRCLES[number-1]}')
        result.append(item)
    return result


def can_retain(previous,specs,excluded,custom_specs=None):
    """Explicit deletion/replacement must never silently retain the removed feed."""
    blocked={e['url'] for e in excluded}
    for i,source in enumerate(previous.get('sources',[]),1):
        number=source.get('slot',i)
        if source.get('custom') or isinstance(number,int) and number>8:
            if not any(s['slot']==number and s['url']==source['url'] for s in custom_specs or []):return False
            continue
        if not isinstance(number,int) or not 1<=number<=len(specs):return False
        spec=specs[number-1]
        if spec['mode']=='pinned':
            if source['url']!=spec['url']:return False
        elif source['url'].rstrip('/') in blocked:return False
    return True


def marks_for(config):
    values=config.get('source_marks',[])
    if not isinstance(values,list) or len(values)>1000:raise ValueError('来源标记最多 1000 条')
    result=[]
    for value in values:
        if not isinstance(value,dict) or value.get('mark') not in ('good','bad'):
            raise ValueError('来源标记应为 good 或 bad')
        result.append(dict(url=public_url(value['url']),name=str(value.get('name',''))[:100],
                           repo=str(value.get('repo','')).lower()[:200],mark=value['mark']))
    return result
