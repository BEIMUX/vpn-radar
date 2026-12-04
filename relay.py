"""Re-arm the queue poller using GitHub's server-side environment wait timer.

Each tick exits after a cheap due check. No runner sleeps, long-lived credential,
third-party scheduler, or proxy is used. Only this repository's job token is used.
"""
import json
import os
from pathlib import Path
import urllib.request

REPOSITORY='BEIMUX/vpn-radar'
WORKFLOW='check.yml'
DELAY_ENVIRONMENT='radar-schedule-delay'
MINIMUM_WAIT_MINUTES=5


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


def schedule_next(settings,request=github_request):
    if settings.get('enabled') is not True:
        return False
    repo=request(f'/repos/{REPOSITORY}')
    if repo.get('private') is not False or repo.get('full_name')!=REPOSITORY or repo.get('default_branch')!='main':
        raise ValueError('备用调度仅允许本项目的公开 main 分支，避免产生收费运行')
    environment=request(f'/repos/{REPOSITORY}/environments/{DELAY_ENVIRONMENT}')
    waits=[r.get('wait_timer') for r in environment.get('protection_rules',[]) if r.get('type')=='wait_timer']
    if not any(type(n) is int and MINIMUM_WAIT_MINUTES<=n<=60 for n in waits):
        raise ValueError('未验证到至少五分钟的 GitHub 等待计时器，拒绝连续触发任务')
    if any(r.get('type')=='required_reviewers' for r in environment.get('protection_rules',[])):
        raise ValueError('调度环境含人工审批规则，不能无人值守运行')
    request(f'/repos/{REPOSITORY}/actions/workflows/{WORKFLOW}/dispatches','POST',
            {'ref':'main','inputs':{'timer_tick':True}})
    return True


if __name__=='__main__':
    if os.environ.get('GITHUB_REPOSITORY')!=REPOSITORY or os.environ.get('GITHUB_REF')!='refs/heads/main':
        raise SystemExit('只允许在指定仓库主分支接续调度')
    enabled=schedule_next(json.loads(Path('scheduler.json').read_text()))
    print('下一次队列检查已提交，由 GitHub 等待五分钟后启动。' if enabled else '备用调度已关闭，不接续运行。')
