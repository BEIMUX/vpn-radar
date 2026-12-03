"""Run one bounded file-check job and export only public, sanitized reports."""
from __future__ import annotations
import argparse
import copy
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

DEDUP_SCOPE='交接摘要中已知公开来源＋本 GitHub 项目已展示的来源；原云端及本地私人历史未迁移，完整去重仍有缺口。'
LIMITATION='仅核对订阅文件下载、格式与更新时间；节点在线率、速度、Shadowrocket 和 v2rayN 实际导入均未验证。'


def read_json(path, default):
    if not path.exists():return copy.deepcopy(default)
    return json.loads(path.read_text(encoding='utf-8'))


def write_json(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    raw=json.dumps(value,ensure_ascii=False,indent=2)+'\n'
    token=os.environ.get('GH_READ_TOKEN','')
    if len(token)>10 and token in raw:raise ValueError('导出内容包含 GitHub 凭证，已拒绝发布')
    temp=path.with_suffix('.tmp')
    temp.write_text(raw,encoding='utf-8')
    temp.replace(path)


def integer(value, low, high, name):
    if isinstance(value,bool):raise ValueError(name+' 必须为整数')
    try:number=int(value)
    except (TypeError,ValueError):raise ValueError(name+' 必须为整数')
    if str(number)!=str(value) or not low<=number<=high:raise ValueError(name+' 超出允许范围')
    return number


def settings_for(config, environ):
    days=integer(environ.get('RADAR_INPUT_DAYS') or config.get('maintenance_days',7),1,365,'维护天数')
    count=integer(environ.get('RADAR_INPUT_CANDIDATES') or config.get('max_sources',24),1,30,'候选上限')
    recheck=environ.get('RADAR_INPUT_RECHECK')
    if recheck is None:recheck=config.get('recheck',False)
    elif recheck in ('true','false'):recheck=recheck=='true'
    else:raise ValueError('二次核对只能为 true 或 false')
    if not isinstance(recheck,bool):raise ValueError('二次核对必须为布尔值')
    return dict(maintenance_days=days,max_sources=count,recheck=recheck,interval=300,budget_mb=1024)


def safe_source(source):
    allowed=('id','name','url','page','repo','discovered_via','status','format','total_nodes',
             'unsupported','maintenance','checks','shadowrocket','v2rayn','reason','change','fetched')
    item={key:copy.deepcopy(source[key]) for key in allowed if key in source}
    # Never export normalized node configs, credentials, raw feed text or fingerprints.
    item.update(node_online_rate=None,download_mbps=None)
    return item


def public_report(task, repository):
    import checker
    results=checker.subscription_results(task)
    run_id=os.environ.get('GITHUB_RUN_ID','')
    run_url=(f'https://github.com/{repository}/actions/runs/{run_id}' if run_id.isdigit()
             else f'https://github.com/{repository}/actions/workflows/check.yml')
    return dict(schema_version=1,repository=repository,id=task['id'],created=task['created'],
                finished=task.get('finished'),status=task['status'],phase=task['phase'],
                settings=task['settings'],result_limit=8,results=[safe_source(s) for s in results],
                audit=[safe_source(s) for s in task['sources']],discovery=task.get('discovery'),
                bytes=task['bytes'],run_url=run_url,logs=task['logs'][-100:],
                dedup_scope=DEDUP_SCOPE,limitation=LIMITATION)


def valid_hashes(values):
    if not isinstance(values,list):return set()
    return {value for value in values if isinstance(value,str) and re.fullmatch('[a-f0-9]{64}',value)}


def run_job(repository, config_path, output):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repository):
        raise ValueError('仓库应为 owner/name')
    config=read_json(config_path,{})
    settings=settings_for(config,os.environ)
    seen=read_json(output/'seen.json',{})
    previous=read_json(output/'history.json',[])
    if not isinstance(previous,list):raise ValueError('历史报告格式错误')
    import checker
    checker.STATE=checker.base_state()
    checker.STATE['settings']=settings
    checker.SEEN_URLS=valid_hashes(seen.get('urls',[]))
    checker.SEEN_REPOS=valid_hashes(seen.get('repos',[]))
    checker.SEEN_NODES=valid_hashes(seen.get('nodes',[]))
    # Exclude this program itself from searches and load only explicitly public inputs.
    checker.STATE['history'].append(dict(name='本项目',url='',repo=repository.lower()))
    sources=config.get('public_sources',[])
    if not isinstance(sources,list) or len(sources)>100:raise ValueError('公开来源最多 100 条')
    for source in sources:
        if not isinstance(source,dict):raise ValueError('公开来源必须包含 name 和 url')
        url=checker.safe_url(source['url'])
        checker.STATE['sources'].append(dict(name=str(source.get('name') or '公开来源')[:100],url=url,page=url))
    retained=config.get('retained',[])
    if retained:
        if len(retained)!=3:raise ValueError('须保留三个指定来源')
        for item,provided in zip(checker.STATE['retained'],retained):
            if provided.get('url'):item['url']=checker.safe_url(provided['url'])
    task=dict(id=uuid.uuid4().hex,created=checker.now(),status='queued',phase='准备核对',
              settings=settings,sources=[],logs=[],delivered=[],bytes=0)
    checker.STATE['tasks']=[task]
    checker.CANCEL.clear()
    checker.log(task,DEDUP_SCOPE)
    checker.run_subscription_checks(task)
    report=public_report(task,repository)
    selected=checker.subscription_results(task)
    prior_nodes=[h for h in seen.get('nodes',[]) if h in checker.SEEN_NODES]
    new_nodes=[]
    for source in selected:
        checker.SEEN_URLS.add(checker.digest(source['url'].rstrip('/')))
        if source.get('repo'):checker.SEEN_REPOS.add(checker.digest(source['repo']))
        new_nodes.extend(source.get('fingerprints',[]))
    # Only this public project's presentations contribute to these hash sets.
    # Old private cloud records are not loaded, copied, or published.
    write_json(output/'seen.json',dict(urls=sorted(checker.SEEN_URLS),repos=sorted(checker.SEEN_REPOS),
                                     nodes=list(dict.fromkeys(prior_nodes+new_nodes))[-100000:]))
    write_json(output/'history.json',[report]+previous[:19])
    write_json(output/'latest.json',report)
    summary=os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary,'a',encoding='utf-8') as stream:
            stream.write(f'### 订阅文件核对\n\n返回 **{len(report["results"])}/8** 条候选。\n\n{LIMITATION}\n\n')
    print(json.dumps(dict(status=report['status'],returned=len(report['results']),result_limit=8),ensure_ascii=False))
    return report


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--repository',default=os.environ.get('GITHUB_REPOSITORY','BEIMUX/vpn-radar'))
    parser.add_argument('--config',type=Path,default=Path('config.json'))
    parser.add_argument('--output',type=Path,default=Path('site/data'))
    args=parser.parse_args()
    # This job uses an ephemeral working directory. Persistent output is allowlisted above.
    with tempfile.TemporaryDirectory(prefix='radar-file-check-') as folder:
        os.environ['RADAR_DATA_DIR']=folder
        run_job(args.repository,args.config,args.output)


if __name__=='__main__':main()
