"""Use short-lived GitHub Actions OIDC signatures to reach the password console."""
import argparse,json,os
from pathlib import Path
import urllib.error,urllib.parse,urllib.request
from prune_custom import NoRedirect,save_remote


def machine_token(origin):
    url=os.environ['ACTIONS_ID_TOKEN_REQUEST_URL'];parts=urllib.parse.urlsplit(url)
    if parts.scheme!='https' or not (parts.hostname or '').endswith('.actions.githubusercontent.com'):
        raise ValueError('任务签名服务地址无效')
    url+=('&' if '?' in url else '?')+urllib.parse.urlencode({'audience':origin})
    req=urllib.request.Request(url,headers={'Authorization':'Bearer '+os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']})
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=25) as response:return json.load(response)['value']


def control_request(base,path,method='GET',payload=None):
    parts=urllib.parse.urlsplit(base)
    if parts.scheme!='https' or parts.username or parts.password or parts.path not in ('','/') or parts.port not in (None,443):raise ValueError('密码工作台地址无效')
    origin=urllib.parse.urlunsplit((parts.scheme,parts.netloc,'','',''))
    token=machine_token(origin)
    req=urllib.request.Request(origin+path,method=method,data=json.dumps(payload).encode() if payload is not None else None,
                              headers={'X-Radar-Task-Token':token,'Content-Type':'application/json','User-Agent':'VPN-Radar-Signed-Task'})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=30) as response:return json.load(response)
    except urllib.error.HTTPError as error:
        detail=error.read(3000).decode(errors='replace')
        try:message=json.loads(detail).get('error','拒绝请求')
        except ValueError:message='外层访问检查拒绝了请求（非应用 JSON 响应）'
        if error.code in (401,403):
            import base64
            segment=token.split('.')[1];claims=json.loads(base64.urlsafe_b64decode(segment+'='*(-len(segment)%4)))
            safe={key:claims.get(key) for key in ('iss','aud','repository','repository_id','ref','workflow_ref','event_name','iat','nbf','exp')}
            print('任务身份范围（不含签名或凭证）：'+json.dumps(safe,ensure_ascii=False))
        raise RuntimeError(f'密码工作台 HTTP {error.code}：{message}') from None


def fetch_config(base,path,request=control_request):
    value=request(base,'/api/worker/config')
    if not value.get('ready'):return False
    config=value['config']
    if not isinstance(config,dict) or len(json.dumps(config))>1000000:raise ValueError('工作台设置格式错误')
    temp=path.with_suffix('.control.tmp');temp.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');temp.replace(path)
    return True


def clean_sources(base,operations,repository,request=control_request,fallback=save_remote):
    if not operations:return 0
    for attempt in range(3):
        try:
            value=request(base,'/api/worker/cleanup','POST',{'operations':operations})
            return value.get('removed',0) if value.get('ready') else fallback(repository,operations)
        except urllib.error.HTTPError as error:
            if error.code!=409 or attempt==2:raise
    return 0


def publish_status(base,phase,config_path,request=control_request):
    config=json.loads(config_path.read_text())
    stamp=int(os.environ.get('RADAR_TASK_REQUEST',config.get('refresh_request',0)))
    return request(base,'/api/worker/status','POST',{'phase':phase,'run_id':os.environ['GITHUB_RUN_ID'],'request':stamp})


def queue_verification(base,request=control_request):
    value=request(base,'/api/worker/request','POST')
    if not value.get('ready') or type(value.get('request')) is not int:
        raise ValueError('工作台尚未初始化，不能提交维护验证请求')
    return value['request']


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--fetch',action='store_true');parser.add_argument('--cleanup',action='store_true')
    parser.add_argument('--request',action='store_true')
    parser.add_argument('--status',choices=('checking','publishing','completed','failed','cancelled'))
    parser.add_argument('--config',type=Path,default=Path('config.json'));parser.add_argument('--report',type=Path,default=Path('site/data/latest.json'))
    args=parser.parse_args();url=os.environ['RADAR_CONTROL_URL']
    if args.fetch:
        ready=fetch_config(url,args.config)
        print('已读取密码工作台设置' if ready else '密码工作台尚未初始化，本轮继续使用仓库已有设置')
        stamp=json.loads(args.config.read_text()).get('refresh_request',0)
        if isinstance(stamp,int) and not isinstance(stamp,bool) and os.environ.get('GITHUB_ENV'):
            with open(os.environ['GITHUB_ENV'],'a') as stream:stream.write(f'RADAR_TASK_REQUEST={stamp}\n')
    if args.cleanup:
        count=clean_sources(url,json.loads(args.report.read_text()).get('custom_removed',[]),os.environ['GITHUB_REPOSITORY'])
        print(f'已自动删除 {count} 条重复或不可读取的自添来源，不补位。')
    if args.status:
        publish_status(url,args.status,args.config)
        print('已同步后台任务状态：'+args.status)
    if args.request:
        stamp=queue_verification(url)
        print(f'已提交工作台刷新请求 {stamp}，等待后续自动轮询处理。')
