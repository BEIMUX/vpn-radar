"""Re-arm the public-repository queue poller with GitHub's short-lived job token."""
import argparse
import json
import os
from pathlib import Path
import time
import urllib.request

REPOSITORY='BEIMUX/vpn-radar'
WORKFLOW='check.yml'
WAIT_SECONDS=300


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def github_request(path,method='GET',payload=None):
    prefix=f'/repos/{REPOSITORY}'
    if not path.startswith(prefix+'/') and path!=prefix:
        raise ValueError('调度请求超出本项目范围')
    req=urllib.request.Request('https://api.github.com'+path,method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={'Authorization':'Bearer '+os.environ['GH_TOKEN'],
                 'Accept':'application/vnd.github+json','Content-Type':'application/json',
                 'X-GitHub-Api-Version':'2022-11-28','User-Agent':'VPN-Radar-Queue-Scheduler'})
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=25) as response:
        raw=response.read()
        return json.loads(raw) if raw else None


def public_repository(request):
    repo=request(f'/repos/{REPOSITORY}')
    if repo.get('private') is not False or repo.get('full_name')!=REPOSITORY or repo.get('default_branch')!='main':
        raise ValueError('备用调度仅允许本项目的公开 main 分支，避免产生收费运行')


def wait_for_tick(settings,request=github_request,sleep=time.sleep,clock=time.monotonic):
    if settings.get('enabled') is not True:
        return False
    public_repository(request)
    started=clock()
    while True:
        remaining=WAIT_SECONDS-(clock()-started)
        if remaining<=0:
            break
        sleep(min(30,remaining))
    return True


def schedule_next(settings,request=github_request,*,timer_tick=False,wait_confirmed=False):
    if settings.get('enabled') is not True:
        return False
    public_repository(request)
    if timer_tick and not wait_confirmed:
        raise ValueError('本轮五分钟等待没有完成，拒绝快速连续触发')
    runs=request(f'/repos/{REPOSITORY}/actions/workflows/{WORKFLOW}/runs?branch=main&per_page=10')
    if any(str(run.get('id'))!=os.environ.get('GITHUB_RUN_ID','') and run.get('status') in ('queued','pending','requested','waiting') for run in runs.get('workflow_runs',[])):
        return 'pending'
    request(f'/repos/{REPOSITORY}/actions/workflows/{WORKFLOW}/dispatches','POST',
            {'ref':'main','inputs':{'timer_tick':True}})
    return True


if __name__=='__main__':
    if os.environ.get('GITHUB_REPOSITORY')!=REPOSITORY or os.environ.get('GITHUB_REF')!='refs/heads/main':
        raise SystemExit('只允许在指定仓库主分支接续调度')
    parser=argparse.ArgumentParser();parser.add_argument('--wait',action='store_true');args=parser.parse_args()
    settings=json.loads(Path('scheduler.json').read_text())
    if args.wait:
        print('开始五分钟队列等待；仅允许公开仓库标准免费运行器。',flush=True)
        enabled=wait_for_tick(settings)
        with open(os.environ['GITHUB_OUTPUT'],'a') as stream:stream.write('waited='+str(enabled).lower()+'\n')
        print('队列等待已完成。' if enabled else '备用调度已关闭。')
    else:
        enabled=schedule_next(settings,timer_tick=os.environ.get('RADAR_TIMER_TICK')=='true',
                              wait_confirmed=os.environ.get('RADAR_WAIT_CONFIRMED')=='true')
        print('已有任务排队，由该任务接续调度，不覆盖它。' if enabled=='pending' else '下一次五分钟队列检查已提交。' if enabled else '备用调度已关闭，不接续运行。')
