"""Cheap hourly gate for the user-configured refresh interval; standard library only."""
import json
import os
from datetime import datetime,timezone,timedelta
from pathlib import Path


def refresh_settings(config):
    enabled=config.get('refresh_enabled',True);hours=config.get('refresh_hours',6)
    if not isinstance(enabled,bool):raise ValueError('自动刷新开关必须为布尔值')
    if isinstance(hours,bool) or not isinstance(hours,int) or not 1<=hours<=168:
        raise ValueError('自动刷新间隔须为 1–168 小时的整数')
    return dict(refresh_enabled=enabled,refresh_hours=hours)


def is_due(config,previous,current,event):
    settings=refresh_settings(config)
    if event not in ('schedule','timer'):return True
    requested=config.get('refresh_request',0);handled=previous.get('last_request',0)
    if isinstance(requested,int) and not isinstance(requested,bool) and requested>handled:return True
    if not settings['refresh_enabled']:return False
    try:
        stamp=datetime.fromisoformat(previous['last_attempt'].replace('Z','+00:00'))
        if stamp.tzinfo is None:return True
    except (KeyError,ValueError,TypeError):return True
    return current>=stamp+timedelta(hours=settings['refresh_hours'])


if __name__=='__main__':
    config=json.loads(Path('config.json').read_text())
    path=Path('site/data/subscription.json')
    prior=json.loads(path.read_text()) if path.exists() else {}
    due=is_due(config,prior,datetime.now(timezone.utc),os.environ.get('RADAR_EVENT',''))
    with open(os.environ['GITHUB_OUTPUT'],'a') as stream:stream.write('run='+str(due).lower()+'\n')
    print('开始刷新' if due else '未到所设刷新时间，跳过本轮文件检查')
