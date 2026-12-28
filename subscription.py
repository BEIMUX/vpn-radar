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
    """Give each source an equal turn; never let a large source fill the feed."""
    groups=[(dict(s,slot=s.get('slot') or i),sorted(snapshots.get(s['url'],[]),key=lambda e:e['fingerprint'])) for i,s in enumerate(sources,1)]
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
    return content,len(lines),[s for index,(s,_) in enumerate(groups) if index in contributors]


def publish(sources, snapshots, site, previous, limit, timestamp, repository,refresh_hours=6,refresh_enabled=True,retain_previous=True):
    """Replace successful feeds atomically; preserve the last success on failure."""
    content,count,contributors=combine(sources,snapshots,limit)
    path=site/'sub.txt'
    metadata=dict(schema_version=1,url=f'https://{repository.split("/")[0].lower()}.github.io/{repository.split("/")[1]}/sub.txt',
                  last_attempt=timestamp,node_limit=limit,refresh_hours=refresh_hours,refresh_enabled=refresh_enabled,
                  node_online_rate=None,download_mbps=None,
                  limitation='仅验证文件下载、格式和维护日期；节点在线率、速度与客户端实际导入未验证。')
    if content:
        site.mkdir(parents=True,exist_ok=True)
        temp=path.with_suffix('.tmp');temp.write_text(content,encoding='ascii');temp.replace(path)
        fields=('name','url','page','repo','discovered_via','file_ref','updated','maintenance','slot','pinned','custom','mark','custom_overlap_notes')
        metadata.update(status='updated',last_successful_update=timestamp,source_count=len(contributors),node_count=count,
                        content_sha256=hashlib.sha256(content.encode()).hexdigest(),
                        sources=[{k:s[k] for k in fields if k in s} for s in contributors])
    else:
        if not retain_previous:
            path.unlink(missing_ok=True)
            previous={}
        for key in ('last_successful_update','source_count','node_count','content_sha256','sources'):
            if key in previous:metadata[key]=previous[key]
        metadata.update(status='retained' if path.exists() and previous.get('node_count') else 'no_data',
                        reason=('本轮没有可汇总的近期原生订阅；继续保留上次成功内容。' if retain_previous
                                else '本轮没有可汇总内容；旧文件不再符合当前来源或节点上限设置，已清除，请等待后续刷新。'))
    return metadata
