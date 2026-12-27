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
from urllib.parse import urlsplit
import subscription
import slots
import prune_custom
from schedule import refresh_settings

DEDUP_SCOPE='交接摘要中已知公开来源＋本 GitHub 项目已展示的来源；原云端及本地私人历史未迁移，完整去重仍有缺口。'
LIMITATION='仅核对订阅文件下载、格式与更新时间；节点在线率、速度、Shadowrocket 和 v2rayN 实际导入均未验证。'
REFRESH_SCOPE='定时重新核对现有公开来源，失效时补充新来源；自动来源最多 8 条，自添来源额外计算；优先不超过 100 节点的自动候选，合并时去重。旧私人历史未迁移，历史去重仍有缺口。'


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
    continuous=config.get('continuous_subscription',False)
    if not isinstance(continuous,bool):raise ValueError('自动订阅设置必须为布尔值')
    maximum=integer(config.get('max_nodes',1000),1,5000,'合并节点上限')
    preferred=integer(config.get('preferred_source_max_nodes',100),1,5000,'优先订阅节点数')
    return dict(maintenance_days=days,max_sources=count,recheck=recheck,interval=300,budget_mb=1024,
                continuous_subscription=continuous,max_nodes=maximum,preferred_source_max_nodes=preferred,**refresh_settings(config))


def safe_source(source):
    allowed=('id','name','url','page','repo','discovered_via','status','format','total_nodes',
             'unsupported','maintenance','checks','shadowrocket','v2rayn','reason','change','fetched','file_ref','slot','pinned','selection_priority','custom')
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
                settings=task['settings'],result_limit=8,automatic_count=sum(not s.get('custom') for s in results),
                custom_count=sum(bool(s.get('custom')) for s in results),results=[safe_source(s) for s in results],
                audit=[safe_source(s) for s in task['sources']],discovery=task.get('discovery'),
                bytes=task['bytes'],run_url=run_url,logs=task['logs'][-100:],
                dedup_scope=REFRESH_SCOPE if task['settings'].get('continuous_subscription') else DEDUP_SCOPE,limitation=LIMITATION)


def valid_hashes(values):
    if not isinstance(values,list):return set()
    return {value for value in values if isinstance(value,str) and re.fullmatch('[a-f0-9]{64}',value)}


def merge_maintenance_records(extracted, stored, parse_date):
    """Merge published-report recovery with the compact persisted state."""
    records={}
    for source in (extracted,stored):
        if not isinstance(source,dict):continue
        for key,record in source.items():
            if not isinstance(key,str) or not isinstance(record,dict):continue
            if not parse_date(record.get('updated_at')):continue
            current=records.get(key)
            if current is None:
                records[key]=copy.deepcopy(record);continue
            new_confirmed=parse_date(record.get('confirmed_at'))
            old_confirmed=parse_date(current.get('confirmed_at'))
            if new_confirmed and (not old_confirmed or new_confirmed>=old_confirmed):
                records[key]=copy.deepcopy(record)
    return records


def updated_maintenance_records(records, task, checker):
    """Persist only confirmed file dates; fallback never refreshes confirmation time."""
    result=copy.deepcopy(records) if isinstance(records,dict) else {}
    for source in task.get('sources',[]):
        maintenance=source.get('maintenance') or {}
        updated_at=maintenance.get('updated_at')
        if not checker.parse_date(updated_at):continue
        confirmed_at=(maintenance.get('last_confirmed_at') or maintenance.get('confirmed_at')
                      or maintenance.get('checked_at') or task.get('finished') or checker.now())
        key=checker.maintenance_key(source)
        result[key]=dict(updated_at=updated_at,confirmed_at=confirmed_at,
                         evidence=maintenance.get('evidence',''),source_url=source.get('url',''))
    cutoff=checker.datetime.now(checker.timezone.utc)-checker.timedelta(days=365)
    kept={key:record for key,record in result.items()
          if checker.parse_date(record.get('updated_at'))
          and checker.parse_date(record.get('updated_at'))>=cutoff}
    if len(kept)>1000:
        ordered=sorted(kept.items(),
                       key=lambda item:checker.parse_date(item[1].get('confirmed_at'))
                       or checker.parse_date(item[1].get('updated_at')),
                       reverse=True)
        kept=dict(ordered[:1000])
    return kept


def run_job(repository, config_path, output):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repository):
        raise ValueError('仓库应为 owner/name')
    config=read_json(config_path,{})
    settings=settings_for(config,os.environ)
    seen=read_json(output/'seen.json',{})
    old_subscription=read_json(output/'subscription.json',{})
    previous=read_json(output/'history.json',[])
    if not isinstance(previous,list):raise ValueError('历史报告格式错误')
    import checker
    latest=read_json(output/'latest.json',{})
    reports=[];seen_reports=set()
    for report in [latest]+previous:
        if not isinstance(report,dict) or not report:continue
        identity=report.get('id') or report.get('finished') or report.get('created')
        if identity in seen_reports:continue
        seen_reports.add(identity);reports.append(report)
    stored_maintenance=read_json(output/'maintenance-history.json',{})
    maintenance_records=merge_maintenance_records(
        checker.maintenance_history_from_reports(reports),stored_maintenance,checker.parse_date)
    checker.STATE=checker.base_state()
    checker.STATE['settings']=settings
    checker.STATE['maintenance_history']=copy.deepcopy(maintenance_records)
    seen_urls=valid_hashes(seen.get('urls',[]));seen_repos=valid_hashes(seen.get('repos',[]))
    seen_nodes=valid_hashes(seen.get('nodes',[]))
    continuous=settings['continuous_subscription']
    specs=slots.specs_for(config) if continuous else None
    custom_specs=slots.custom_for(config) if continuous else []
    removed=[]
    original_custom={s.get('slot',i):s for i,s in enumerate(config.get('custom_sources',[]),9)}
    def remove_custom(spec,reason,detail):
        removed.append(prune_custom.removal(original_custom[spec['slot']],spec['slot'],reason,detail))
    excluded=slots.exclusions_for(config)
    checker.STATE['slot_specs']=specs
    checker.STATE['excluded_sources']=excluded
    checker.STATE['custom_specs']=custom_specs
    checker.SEEN_URLS=set() if continuous else seen_urls.copy()
    checker.SEEN_REPOS=set() if continuous else seen_repos.copy()
    checker.SEEN_NODES=set() if continuous else seen_nodes.copy()
    checker.VERIFIED_URIS.clear()
    # Exclude this program itself from searches and load only explicitly public inputs.
    checker.STATE['history'].append(dict(name='本项目',url='',repo=repository.lower()))
    sources=config.get('public_sources',[])
    if not isinstance(sources,list) or len(sources)>100:raise ValueError('公开来源最多 100 条')
    if continuous:
        pool=old_subscription.get('sources') or latest.get('results',[])
        pool=[copy.deepcopy(s) for s in pool if not s.get('custom') and (s.get('slot') or 1)<=8]
        # A source filtered only because its update-record query failed is absent
        # from subscription.json. Recover its slot from the newest published
        # report when an older confirmed date is still inside the window.
        pool_slots={s.get('slot') for s in pool};pool_urls={slots.url_key(s['url']) for s in pool if s.get('url')}
        for source in checker.maintenance_recovery_sources(
                reports,maintenance_records,settings['maintenance_days']):
            if source.get('slot') in pool_slots or slots.url_key(source['url']) in pool_urls:continue
            pool.append(source);pool_slots.add(source.get('slot'));pool_urls.add(slots.url_key(source['url']))
        seeds=(slots.seed_sources(specs,pool,excluded) if specs else pool[:8])
        automatic_urls={slots.url_key(s['url']) for s in seeds}
        seen_custom=set();kept=[]
        for spec in custom_specs:
            key=slots.url_key(spec['url'])
            if key in automatic_urls or key in seen_custom:
                remove_custom(spec,'duplicate','地址与前八条或其他自添来源重复，自动删除')
            else:kept.append(spec);seen_custom.add(key)
        custom_specs=kept
        checker.STATE['custom_specs']=custom_specs
        sources=custom_specs+seeds+sources
    for source in sources:
        if not isinstance(source,dict):raise ValueError('公开来源必须包含 name 和 url')
        url=source['url'];parts=urlsplit(url)
        if parts.scheme not in ('http','https') or not parts.hostname or parts.username or parts.password or parts.port not in (None,80,443):
            raise ValueError('公开来源必须是 HTTP(S) 地址，端口限 80/443')
        # Resolve and validate each host during its own download, so one dead pool URL cannot abort all sources.
        loaded={k:copy.deepcopy(source[k]) for k in ('file_ref','discovered_via','updated','page','slot','pinned','custom') if k in source}
        loaded.update(name=str(source.get('name') or '公开来源')[:100],url=url)
        loaded.setdefault('page',url)
        checker.STATE['sources'].append(loaded)
    retained=config.get('retained',[])
    if retained:
        if len(retained)!=3:raise ValueError('须保留三个指定来源')
        for item,provided in zip(checker.STATE['retained'],retained):
            if provided.get('url'):item['url']=checker.safe_url(provided['url'])
    task=dict(id=uuid.uuid4().hex,created=checker.now(),status='queued',phase='准备核对',
              settings=settings,sources=[],logs=[],delivered=[],bytes=0)
    checker.STATE['tasks']=[task]
    checker.CANCEL.clear()
    checker.log(task,REFRESH_SCOPE if continuous else DEDUP_SCOPE)
    checker.run_subscription_checks(task)
    initial=checker.subscription_results(task)
    automatic=[s for s in initial if not s.get('custom')]
    automatic_urls={slots.url_key(s['url']) for s in automatic}
    automatic_contents={frozenset(s.get('fingerprints',[])) for s in automatic if s.get('fingerprints')}
    retained_custom=[]
    for spec in custom_specs:
        source=next((s for s in task['sources'] if s.get('custom') and s['slot']==spec['slot']),None)
        reason=None;detail=''
        if slots.url_key(spec['url']) in automatic_urls:
            reason='duplicate';detail='地址与本轮前八条重复，自动删除'
        elif source and source.get('status')=='content_checked' and frozenset(source.get('fingerprints',[])) in automatic_contents:
            reason='duplicate';detail='可解析节点内容与前八条完全相同，自动删除'
        elif source and source.get('status')=='check_failed':
            reason='unavailable';detail='下载或解析检查失败，自动删除且不补位：'+source.get('reason','')
        if reason:
            remove_custom(spec,reason,detail)
            if source:source.update(status='removed',reason=detail)
        else:retained_custom.append(spec)
    custom_specs=retained_custom
    if removed:prune_custom.save_local(config_path,removed)
    report=public_report(task,repository)
    report['custom_removed']=removed
    selected=checker.subscription_results(task)
    if continuous:
        metadata=subscription.publish(selected,checker.VERIFIED_URIS,output.parent,old_subscription,
                                      settings['max_nodes'],checker.now(),repository,
                                      refresh_hours=settings['refresh_hours'],refresh_enabled=settings['refresh_enabled'],
                                      retain_previous=(slots.can_retain(old_subscription,specs,excluded,custom_specs) if specs else True)
                                      and old_subscription.get('node_count',0)<=settings['max_nodes'])
        metadata['last_request']=config.get('refresh_request',0)
        write_json(output/'subscription.json',metadata)
        report['subscription']=metadata
        if specs:report['slots']=slots.report_slots(specs,task,selected)
        report['custom_sources']=[]
        for spec in custom_specs:
            source=next((s for s in task['sources'] if s.get('custom') and s['slot']==spec['slot']),{})
            report['custom_sources'].append(dict(safe_source(source),slot=spec['slot'],name=spec['name'],url=spec['url'],custom=True,
                                                status=source.get('status','pending'),reason=source.get('reason','尚未完成本轮读取检查；不自动补充替代来源')))
    prior_nodes=[h for h in seen.get('nodes',[]) if h in seen_nodes]
    new_nodes=[]
    for source in selected:
        seen_urls.add(checker.digest(source['url'].rstrip('/')))
        if source.get('repo'):seen_repos.add(checker.digest(source['repo']))
        new_nodes.extend(source.get('fingerprints',[]))
    # Only this public project's presentations contribute to these hash sets.
    # Old private cloud records are not loaded, copied, or published.
    write_json(output/'seen.json',dict(urls=sorted(seen_urls),repos=sorted(seen_repos),
                                     nodes=list(dict.fromkeys(prior_nodes+new_nodes))[-100000:]))
    maintenance_records=updated_maintenance_records(
        checker.STATE.get('maintenance_history',maintenance_records),task,checker)
    write_json(output/'maintenance-history.json',maintenance_records)
    write_json(output/'history.json',[report]+previous[:19])
    write_json(output/'latest.json',report)
    summary=os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary,'a',encoding='utf-8') as stream:
            stream.write(f'### 订阅文件核对\n\n自动来源 **{report["automatic_count"]}/8** 条，另有 **{report["custom_count"]}** 条可读取自添来源。\n\n{LIMITATION}\n\n')
            if continuous:
                stream.write(f'自动订阅：{metadata["url"]}\n\n状态：{metadata["status"]}，节点：{metadata.get("node_count",0)}\n')
    print(json.dumps(dict(status=report['status'],returned=report['automatic_count'],custom=report['custom_count'],result_limit=8),ensure_ascii=False))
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
