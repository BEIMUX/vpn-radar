"""Build a bounded native subscription from the exact snapshots already checked.

No network calls or node connections occur in this module.
"""
from __future__ import annotations
import base64
import hashlib
import ipaddress
import json
import os
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit, unquote,quote
from slots import circle


def insecure_key(key):
    return re.sub(r'[-_]', '', key.lower()) in {
        'allowinsecure', 'insecure', 'skipcertverify', 'allowinsecureciphers'}


def exportable_entries(entries):
    """Preserve native protocol options while dropping unsafe TLS overrides."""
    result=[]
    token=os.environ.get('GH_READ_TOKEN','')
    for entry in entries:
        raw=entry.get('uri')
        if not raw or len(raw)>16384 or any(ord(c)<32 or ord(c)==127 for c in raw):continue
        server=entry['node']['server'].rstrip('.').lower()
        if not server or server=='localhost' or server.endswith(('.localhost','.local')):continue
        try:
            if not ipaddress.ip_address(server).is_global:continue
        except ValueError:pass
        decoded=unquote(raw)+'\n'+json.dumps(entry['node'],ensure_ascii=False)
        if raw.lower().startswith('vmess://'):
            payload=raw.split('://',1)[1]
            data=json.loads(base64.urlsafe_b64decode(payload+'='*(-len(payload)%4)))
            decoded+='\n'+json.dumps(data,ensure_ascii=False)
            data={k:v for k,v in data.items() if not insecure_key(k)}
            raw='vmess://'+base64.b64encode(json.dumps(data,ensure_ascii=False,separators=(',',':')).encode()).decode()
        else:
            parts=urlsplit(raw)
            query=urlencode([(k,v) for k,v in parse_qsl(parts.query,keep_blank_values=True) if not insecure_key(k)])
            raw=urlunsplit((parts.scheme,parts.netloc,parts.path,query,parts.fragment))
        if len(token)>10 and token in decoded:continue
        if re.search(r'\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})',decoded):continue
        result.append(dict(uri=raw,fingerprint=entry['fingerprint']))
    return result


# Mainland-China node removal, by display-name markers only (approved by the
# user 2027-01-03). Hong Kong / Taiwan / Macau markers always win and keep
# the node; a name with no region marker is kept. No IP geolocation and no
# node connections: free offline geo data is too unreliable for HK/TW edges,
# and resolving node hosts would break the no-node-contact rule. The trade-off
# is deliberate under-removal: unlabelled mainland nodes stay.
_KEEP_MARKERS=re.compile(
    r'香港|港島|港岛|九龍|九龙|新界|台灣|台湾|臺北|台北|臺中|台中|臺南|台南|高雄|'
    r'澳門|澳门|🇭🇰|🇹🇼|🇲🇴|HONG\s*KONG|TAIWAN|TAIPEI|KAOHSIUNG|TAICHUNG|TAINAN|'
    r'MACAU|MACAO|HKG|TWN|(?<![A-Z])HK(?![A-Z])|(?<![A-Z])TW(?![A-Z])|(?<![A-Z])MO(?![A-Z])',
    re.IGNORECASE)
_MAINLAND_MARKERS=re.compile(
    r'中國大陸|中国大陆|大陸|大陆|中國|中国|內地|内地|🇨🇳|'
    r'北京|上海|廣州|广州|深圳|成都|重慶|重庆|天津|武漢|武汉|西安|南京|杭州|蘇州|苏州|'
    r'鄭州|郑州|長沙|长沙|瀋陽|沈阳|大連|大连|青島|青岛|濟南|济南|哈爾濱|哈尔滨|長春|长春|'
    r'石家莊|石家庄|太原|合肥|福州|廈門|厦门|南昌|昆明|貴陽|贵阳|南寧|南宁|海口|三亞|三亚|'
    r'蘭州|兰州|銀川|银川|西寧|西宁|烏魯木齊|乌鲁木齐|呼和浩特|拉薩|拉萨|東莞|东莞|佛山|'
    r'寧波|宁波|無錫|无锡|常州|徐州|唐山|保定|洛陽|洛阳|開封|开封|中山|惠州|汕頭|汕头|'
    r'廣東|广东|江蘇|江苏|浙江|山東|山东|河南|河北|四川|湖北|湖南|安徽|福建|江西|遼寧|辽宁|'
    r'吉林|黑龍江|黑龙江|陝西|陕西|山西|雲南|云南|貴州|贵州|廣西|广西|海南|甘肅|甘肃|青海|'
    r'寧夏|宁夏|新疆|西藏|內蒙古|内蒙古|內蒙|内蒙|'
    r'MAINLAND|CHINA|BEIJING|SHANGHAI|GUANGZHOU|SHENZHEN|CHENGDU|CHONGQING|TIANJIN|'
    r'WUHAN|XI.?AN|NANJING|HANGZHOU|SUZHOU|ZHENGZHOU|CHANGSHA|SHENYANG|DALIAN|'
    r'QINGDAO|JINAN|HARBIN|CHANGCHUN|KUNMING|GUIYANG|NANNING|HAIKOU|SANYA|LANZHOU|'
    r'URUMQI|HOHHOT|LHASA|DONGGUAN|FOSHAN|NINGBO|WUXI|XIAMEN|FUZHOU|HEFEI|TAIYUAN|'
    r'SHIJIAZHUANG|(?<![A-Z])CHN(?![A-Z])',
    re.IGNORECASE)
# Note: no 珠海/ZHUHAI marker -- "zhuhai.uk" is a source domain that
# appears inside node names (NL - zhuhai.uk 01) and must not match.
# Bare "CN" as a location code (CN-01, [CN], CN VLESS). "YT-CN" style tags
# describe a service region, not the node location, so they never match.
_CN_CODE=re.compile(r'(?<![A-Z0-9])CN(?![A-Z0-9])',re.IGNORECASE)
_SERVICE_REGION_TAG=re.compile(r'(?:YT|NF|GPT|DISNEY|D\+|HBO|AMAZON|PRIME)[-\s]?CN\b',re.IGNORECASE)


def node_display_name(raw):
    if raw.lower().startswith('vmess://'):
        try:
            value=raw.split('://',1)[1]
            data=json.loads(base64.urlsafe_b64decode(value+'='*(-len(value)%4)))
            return str(data.get('ps') or '')
        except Exception:
            return ''
    return unquote(urlsplit(raw).fragment)


def is_mainland_node(raw):
    """True only when the display name clearly marks mainland China."""
    name=node_display_name(raw)
    if not name or _KEEP_MARKERS.search(name):
        return False
    if _MAINLAND_MARKERS.search(name):
        return True
    return bool(_CN_CODE.search(_SERVICE_REGION_TAG.sub('',name)))


def prefix_name(raw,number,fingerprint):
    prefix=circle(number)+' '
    if raw.lower().startswith('vmess://'):
        value=raw.split('://',1)[1]
        data=json.loads(base64.urlsafe_b64decode(value+'='*(-len(value)%4)))
        name=str(data.get('ps') or '节点 '+fingerprint[:8])
        data['ps']=prefix+re.sub(r'^[①-⑳㉑-㉟㊱-㊿]\s*','',name)
        return 'vmess://'+base64.b64encode(json.dumps(data,ensure_ascii=False,separators=(',',':')).encode()).decode()
    parts=urlsplit(raw)
    name=unquote(parts.fragment) or '节点 '+fingerprint[:8]
    name=prefix+re.sub(r'^[①-⑳㉑-㉟㊱-㊿]\s*','',name)
    return urlunsplit((parts.scheme,parts.netloc,parts.path,parts.query,quote(name,safe='')))


def combine(sources, snapshots, limit):
    """Give each source an equal turn; never let a large source fill the feed.

    Mainland-China nodes (by name marker, HK/TW/MO kept) are removed here,
    at merge time only: source entries, marks and selection rules upstream
    are untouched, including the user's custom sources. Returns removal
    stats per source so the console/report can show what was dropped.
    """
    groups=[];removed_by_source=[]
    for i,s in enumerate(sources,1):
        source=dict(s,slot=s.get('slot') or i)
        entries=sorted(snapshots.get(s['url'],[]),key=lambda e:e['fingerprint'])
        kept=[e for e in entries if not is_mainland_node(e['uri'])]
        removed=len(entries)-len(kept)
        if removed:
            removed_by_source.append(dict(slot=source['slot'],name=source.get('name',''),
                                          custom=bool(source.get('custom')),removed=removed))
        groups.append((source,kept))
    seen=set();lines=[];contributors=set();position=0
    while len(lines)<limit and any(position<len(entries) for _,entries in groups):
        # Contributors are tracked by group index, not URL: a good-marked
        # automatic feed kept despite duplicating a custom feed may share
        # the custom feed's URL, and both must count as sources.
        for index,(source,entries) in enumerate(groups):
            if position>=len(entries):continue
            entry=entries[position]
            if entry['fingerprint'] in seen:continue
            seen.add(entry['fingerprint']);lines.append(prefix_name(entry['uri'],source['slot'],entry['fingerprint']));contributors.add(index)
            if len(lines)>=limit:break
        position+=1
    content=(base64.b64encode(('\n'.join(lines)+'\n').encode()).decode()+'\n') if lines else None
    stats=dict(mainland_removed=sum(r['removed'] for r in removed_by_source),
               mainland_removed_by_source=removed_by_source)
    return content,len(lines),[s for index,(s,_) in enumerate(groups) if index in contributors],stats


def publish(sources, snapshots, site, previous, limit, timestamp, repository,refresh_hours=6,refresh_enabled=True,retain_previous=True):
    """Replace successful feeds atomically; preserve the last success on failure."""
    content,count,contributors,stats=combine(sources,snapshots,limit)
    path=site/'sub.txt'
    metadata=dict(schema_version=1,url=f'https://{repository.split("/")[0].lower()}.github.io/{repository.split("/")[1]}/sub.txt',
                  last_attempt=timestamp,node_limit=limit,refresh_hours=refresh_hours,refresh_enabled=refresh_enabled,
                  node_online_rate=None,download_mbps=None,
                  limitation='仅验证文件下载、格式和维护日期；节点在线率、速度与客户端实际导入未验证。大陆节点按名称标记剔除（港澳台保留、无标记保留），未做 IP 地理判定。')
    if content:
        site.mkdir(parents=True,exist_ok=True)
        temp=path.with_suffix('.tmp');temp.write_text(content,encoding='ascii');temp.replace(path)
        fields=('name','url','page','repo','discovered_via','file_ref','updated','maintenance','slot','pinned','custom','mark','custom_overlap_notes')
        metadata.update(status='updated',last_successful_update=timestamp,source_count=len(contributors),node_count=count,
                        mainland_removed=stats['mainland_removed'],
                        mainland_removed_by_source=stats['mainland_removed_by_source'],
                        content_sha256=hashlib.sha256(content.encode()).hexdigest(),
                        sources=[{k:s[k] for k in fields if k in s} for s in contributors])
    else:
        if not retain_previous:
            path.unlink(missing_ok=True)
            previous={}
        for key in ('last_successful_update','source_count','node_count','content_sha256','sources',
                    'mainland_removed','mainland_removed_by_source'):
            if key in previous:metadata[key]=previous[key]
        metadata.update(status='retained' if path.exists() and previous.get('node_count') else 'no_data',
                        reason=('本轮没有可汇总的近期原生订阅；继续保留上次成功内容。' if retain_previous
                                else '本轮没有可汇总内容；旧文件不再符合当前来源或节点上限设置，已清除，请等待后续刷新。'))
    return metadata
