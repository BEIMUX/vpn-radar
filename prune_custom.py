"""Persist exact custom-source removals without overwriting newer user edits."""
from __future__ import annotations
import argparse
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.request


def entry_hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def removal(raw,slot,reason,detail):
    return dict(slot=slot,url=raw['url'],name=str(raw.get('name',''))[:100],
                config_hash=entry_hash(raw),reason=reason,detail=detail)


def apply_removals(config,operations):
    result=copy.deepcopy(config);kept=[];removed=0
    for i,item in enumerate(config.get('custom_sources',[]),9):
        if any(op['slot']==item.get('slot',i) and op['config_hash']==entry_hash(item) for op in operations):removed+=1
        else:kept.append(item)
    if removed:result['custom_sources']=kept
    return result,removed


def save_local(path,operations):
    config=json.loads(path.read_text(encoding='utf-8'))
    updated,count=apply_removals(config,operations)
    if count:
        raw=json.dumps(updated,ensure_ascii=False,indent=2)+'\n'
        for name in ('GH_TOKEN','GH_READ_TOKEN'):
            token=os.environ.get(name,'')
            if len(token)>10 and token in raw:raise ValueError('配置中检测到运行凭证，拒绝写入')
        temporary=path.with_suffix('.cleanup.tmp');temporary.write_text(raw,encoding='utf-8');temporary.replace(path)
    return count


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


def github_request(repository,method,payload=None):
    token=os.environ['GH_TOKEN']
    url=f'https://api.github.com/repos/{repository}/contents/config.json'
    if method=='GET':url+='?ref=main'
    req=urllib.request.Request(url,data=json.dumps(payload).encode() if payload else None,method=method,
        headers={'Authorization':'Bearer '+token,'Accept':'application/vnd.github+json',
                 'X-GitHub-Api-Version':'2022-11-28','User-Agent':'VPN-Radar-Custom-Cleanup','Content-Type':'application/json'})
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=25) as response:return json.load(response)


def save_remote(repository,operations,request=github_request):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repository):raise ValueError('仓库格式错误')
    if not operations:return 0
    for attempt in range(3):
        current=request(repository,'GET')
        config=json.loads(base64.b64decode(current['content']).decode('utf-8-sig'))
        updated,count=apply_removals(config,operations)
        if not count:return 0
        raw=json.dumps(updated,ensure_ascii=False,indent=2)+'\n'
        token=os.environ.get('GH_TOKEN','')
        if len(token)>10 and token in raw:raise ValueError('配置中检测到运行凭证，拒绝发布')
        try:
            request(repository,'PUT',dict(message='Remove duplicate or unavailable custom subscriptions [skip ci]',
                    branch='main',sha=current['sha'],content=base64.b64encode(raw.encode()).decode()))
            return count
        except urllib.error.HTTPError as error:
            if error.code!=409 or attempt==2:raise
    return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--repository');parser.add_argument('--config',type=Path,default=Path('config.json'))
    parser.add_argument('--report',type=Path,default=Path('site/data/latest.json'));args=parser.parse_args()
    operations=json.loads(args.report.read_text()).get('custom_removed',[])
    count=save_remote(args.repository,operations) if args.repository else save_local(args.config,operations)
    print(f'已删除 {count} 条重复或不可读取的自添来源；其他来源与设置保留。')
