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
    req=urllib.request.Request(origin+path,method=method,data=json.dumps(payload).encode() if payload is not None else None,
                              headers={'Authorization':'Bearer '+machine_token(origin),'Content-Type':'application/json','User-Agent':'VPN-Radar-Signed-Task'})
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=30) as response:return json.load(response)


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


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--fetch',action='store_true');parser.add_argument('--cleanup',action='store_true')
    parser.add_argument('--config',type=Path,default=Path('config.json'));parser.add_argument('--report',type=Path,default=Path('site/data/latest.json'))
    args=parser.parse_args();url=os.environ['RADAR_CONTROL_URL']
    if args.fetch:print('已读取密码工作台设置' if fetch_config(url,args.config) else '密码工作台尚未初始化，本轮继续使用仓库已有设置')
    if args.cleanup:
        count=clean_sources(url,json.loads(args.report.read_text()).get('custom_removed',[]),os.environ['GITHUB_REPOSITORY'])
        print(f'已自动删除 {count} 条重复或不可读取的自添来源，不补位。')
