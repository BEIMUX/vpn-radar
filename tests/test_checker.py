import base64, json, unittest, os, tempfile
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from urllib.error import HTTPError, URLError
_test_data=tempfile.TemporaryDirectory(prefix='radar-github-tests-')
os.environ['RADAR_DATA_DIR']=_test_data.name
import checker as radar
SS='ss://YWVzLTI1Ni1nY206dGVzdA==@example.com:443#node'
RECENT_HTTP_DATE=format_datetime(datetime.now(timezone.utc)-timedelta(days=1),usegmt=True)


class SubscriptionTests(unittest.TestCase):
    def test_discovery_interleaves_sources_instead_of_one_repo_filling_cap(self):
        repos=[{'full_name':name,'contents_url':'https://api.github.com/repos/'+name+'/contents/{+path}',
                'html_url':'https://github.com/'+name,'pushed_at':radar.now()} for name in ['one/nodes','two/nodes']]
        def fake_fetch(url,*args):
            if '/search/' in url:return json.dumps({'items':repos}),{}
            repo='one/nodes' if '/one/' in url else 'two/nodes'
            return json.dumps([{'name':f'v2ray{i}.txt','type':'file','download_url':f'https://raw.githubusercontent.com/{repo}/main/v2ray{i}.txt'} for i in range(20)]),{}
        task={'settings':{**radar.DEFAULTS,'max_sources':1},'logs':[]}
        with patch('checker.fetch',side_effect=fake_fetch),patch('checker.log'):
            sources=radar.discover(task)
        self.assertEqual(len(sources),6)
        self.assertNotEqual(sources[0]['repo'],sources[1]['repo'])

    def test_gitlab_nested_files_are_considered(self):
        project={'id':4,'path_with_namespace':'team/public-sub','web_url':'https://gitlab.com/team/public-sub','default_branch':'main'}
        def fake_fetch(url,*args):
            if '/search/' in url:return '{"items":[]}',{}
            if '/repository/tree?' in url:return '[{"type":"blob","path":"subscriptions/shadowrocket.txt"}]',{}
            return json.dumps([project]),{}
        task={'settings':radar.DEFAULTS,'logs':[]}
        with patch('checker.fetch',side_effect=fake_fetch),patch('checker.log'):
            sources=radar.discover(task)
        self.assertEqual(len(sources),1)
        self.assertEqual(sources[0]['url'],'https://gitlab.com/team/public-sub/-/raw/main/subscriptions/shadowrocket.txt')
        self.assertEqual(task['discovery']['platforms']['GitLab']['projects'],1)

    def test_base64_and_name_changes_do_not_defeat_dedup(self):
        content=SS+'\n'+SS.replace('#node','#different')
        entries,fmt,bad=radar.parse_subscription(base64.b64encode(content.encode()).decode())
        self.assertEqual(len(entries),1)
        self.assertEqual(fmt,'URI / Base64')
        self.assertEqual(bad,0)

    def test_invalid_and_unsupported_lines_are_not_successful_nodes(self):
        entries,fmt,bad=radar.parse_subscription(SS+'\nssr://bad\nvless://broken')
        self.assertEqual(len(entries),1)
        self.assertEqual(bad,2)

    def test_yaml_isolated_from_remote_rules_and_tls_verification_preserved(self):
        content='''proxies:
  - name: Fake name
    type: ss
    server: example.com
    port: 443
    cipher: aes-256-gcm
    password: test
    skip-cert-verify: true
rules: [MATCH,DIRECT]
external-controller: 0.0.0.0:9999
'''
        entries,fmt,_=radar.parse_subscription(content)
        self.assertEqual(fmt,'Clash YAML')
        self.assertFalse(entries[0]['node']['skip-cert-verify'])
        self.assertNotIn('rules',entries[0]['node'])
        self.assertEqual(entries[0]['fingerprint'],radar.parse_subscription(SS)[0][0]['fingerprint'])

    def test_vmess_websocket_and_tls(self):
        d={'add':'example.com','port':'443','id':'00000000-0000-0000-0000-000000000000','aid':0,'net':'ws','tls':'tls','host':'example.com','path':'/ws'}
        n=radar.uri_node('vmess://'+base64.b64encode(json.dumps(d).encode()).decode())
        self.assertTrue(n['tls']);self.assertEqual(n['ws-opts']['path'],'/ws')

    def test_vless_reality(self):
        n=radar.uri_node('vless://test@example.com:443?security=reality&pbk=key&sid=abc&fp=chrome&type=tcp')
        self.assertEqual(n['reality-opts']['public-key'],'key')

    def test_public_only_downloads_and_redirects(self):
        for url in ['file:///etc/passwd','https://user:pass@example.com/sub','https://example.com:999/sub']:
            with self.assertRaises(ValueError):radar.safe_url(url)
        with patch('socket.getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]):
            with self.assertRaises(ValueError):radar.safe_url('https://localhost/sub')

class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        radar.STATE.pop('maintenance_cache',None)
        radar.STATE['maintenance_history']={}

    def remember(self,source,updated_at,confirmed_at=None):
        radar.STATE['maintenance_history'][radar.maintenance_key(source)]=dict(
            updated_at=updated_at,confirmed_at=confirmed_at or radar.now(),
            evidence='GitHub 订阅文件提交记录',source_url=source['url'])

    def test_repository_activity_cannot_replace_file_commit_date(self):
        source=dict(url='https://raw.githubusercontent.com/public/nodes/main/sub',updated=radar.now())
        old=(datetime.now(timezone.utc)-timedelta(days=90)).isoformat()
        rows=[dict(commit=dict(committer=dict(date=old)))]
        with patch('checker.fetch',return_value=(json.dumps(rows),{})):
            result=radar.maintenance_check(source,{'last_modified':RECENT_HTTP_DATE},30)
        self.assertFalse(result['recent'])
        self.assertEqual(result['updated_at'],old)
        self.assertIn('超过 30 天',result['reason'])

    def test_exact_file_path_and_slash_branch_are_queried_and_cached(self):
        ref=dict(platform='GitHub',project='public/nodes',ref='release/latest',path='daily/sub link.txt')
        source=dict(url='https://raw.githubusercontent.com/public/nodes/release%2Flatest/daily/sub%20link.txt',file_ref=ref)
        rows=[dict(commit=dict(committer=dict(date=radar.now())))]
        with patch('checker.fetch',return_value=(json.dumps(rows),{})) as fetch:
            first=radar.maintenance_check(source,{},30)
            second=radar.maintenance_check(source,{},30)
        self.assertTrue(first['recent']);self.assertTrue(second['cached'])
        fetch.assert_called_once()
        query=radar.urllib.parse.parse_qs(radar.urllib.parse.urlsplit(fetch.call_args.args[0]).query)
        self.assertEqual(query['sha'],['release/latest'])
        self.assertEqual(query['path'],['daily/sub link.txt'])

    def test_gitlab_file_commit_query_supports_nested_namespace(self):
        source=dict(url='https://gitlab.com/group/sub/project/-/raw/main/subscriptions/v2ray.txt')
        with patch('checker.fetch',return_value=(json.dumps([{'committed_date':radar.now()}]),{})) as fetch:
            result=radar.maintenance_check(source,{},30)
        self.assertTrue(result['recent'])
        self.assertIn('/projects/group%2Fsub%2Fproject/repository/commits?',fetch.call_args.args[0])

    def test_unknown_and_future_dates_are_excluded(self):
        source=dict(url='https://example.com/sub',updated=radar.now())
        future=format_datetime(datetime.now(timezone.utc)+timedelta(days=1),usegmt=True)
        for value in (None,'broken',future):
            with self.subTest(value=value):
                self.assertFalse(radar.maintenance_check(source,{'last_modified':value},30)['recent'])

    def test_declared_http_date_is_labelled_and_checked_against_window(self):
        result=radar.maintenance_check({'url':'https://example.com/sub'}, {'last_modified':RECENT_HTTP_DATE},30)
        self.assertTrue(result['recent'])
        self.assertIn('发布者声明',result['evidence'])

    def test_rate_limit_never_implies_recent_or_repeats_blocked_api(self):
        blocked=set()
        error=HTTPError('https://api.github.com',403,'rate limit',None,None)
        with patch('checker.fetch',side_effect=error) as fetch:
            for leaf in ('one','two'):
                source={'url':'https://raw.githubusercontent.com/public/nodes/main/'+leaf}
                result=radar.maintenance_check(source,{},30,blocked)
                self.assertFalse(result['recent']);self.assertIn('限流',result['reason'])
        fetch.assert_called_once()

    def test_query_failure_retains_last_confirmed_date_inside_window(self):
        source={'url':'https://raw.githubusercontent.com/public/nodes/main/sub'}
        updated=(datetime.now(timezone.utc)-timedelta(days=2)).isoformat()
        confirmed=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        self.remember(source,updated,confirmed)
        error=HTTPError('https://api.github.com',500,'server error',None,None)
        with patch('checker.fetch',side_effect=error):
            result=radar.maintenance_check(source,{},7,{})
        self.assertTrue(result['recent']);self.assertTrue(result['fallback'])
        self.assertEqual(result['updated_at'],updated)
        self.assertEqual(result['last_confirmed_at'],confirmed)
        self.assertEqual(result['query_error_category'],'http_error')
        self.assertIn('沿用上次确认的更新时间',result['reason'])
        self.assertIn('本轮查询失败，沿用上次确认',result['evidence'])
        self.assertNotIn('限流',result['reason'])

    def test_query_failure_without_history_is_filtered_and_classified(self):
        source={'url':'https://raw.githubusercontent.com/public/nodes/main/sub'}
        with patch('checker.fetch',side_effect=URLError(TimeoutError('timed out'))):
            result=radar.maintenance_check(source,{},7,{})
        self.assertFalse(result['recent']);self.assertFalse(result['fallback'])
        self.assertEqual(result['query_error_category'],'network_timeout')
        self.assertIn('没有上次确认记录',result['reason'])
        self.assertNotIn('限流',result['reason'])

    def test_query_failure_with_expired_history_is_filtered(self):
        source={'url':'https://raw.githubusercontent.com/public/nodes/main/sub'}
        updated=(datetime.now(timezone.utc)-timedelta(days=8)).isoformat()
        self.remember(source,updated)
        with patch('checker.fetch',return_value=('[]',{})):
            result=radar.maintenance_check(source,{},7,{})
        self.assertFalse(result['recent'])
        self.assertEqual(result['query_error_category'],'empty_response')
        self.assertIn('上次确认的更新时间已超过 7 天',result['reason'])

    def test_explicit_old_date_overrides_recent_history(self):
        source={'url':'https://raw.githubusercontent.com/public/nodes/main/sub'}
        self.remember(source,radar.now())
        old=(datetime.now(timezone.utc)-timedelta(days=90)).isoformat()
        rows=[dict(commit=dict(committer=dict(date=old)))]
        with patch('checker.fetch',return_value=(json.dumps(rows),{})):
            result=radar.maintenance_check(source,{},7,{})
        self.assertFalse(result['recent']);self.assertFalse(result['fallback'])
        self.assertEqual(result['query_status'],'confirmed')
        self.assertEqual(radar.STATE['maintenance_history'][radar.maintenance_key(source)]['updated_at'],old)

    def test_successful_query_updates_history(self):
        source={'url':'https://raw.githubusercontent.com/public/nodes/main/sub'}
        updated=(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat()
        rows=[dict(commit=dict(committer=dict(date=updated)))]
        with patch('checker.fetch',return_value=(json.dumps(rows),{})):
            result=radar.maintenance_check(source,{},7,{})
        record=radar.STATE['maintenance_history'][radar.maintenance_key(source)]
        self.assertTrue(result['recent']);self.assertEqual(record['updated_at'],updated)
        self.assertEqual(record['confirmed_at'],result['checked_at'])

    def test_rate_limit_fallback_is_truthful_and_blocked_query_is_not_repeated(self):
        blocked={}
        sources=[{'url':'https://raw.githubusercontent.com/public/nodes/main/'+leaf}
                 for leaf in ('one','two')]
        for source in sources:self.remember(source,radar.now())
        error=HTTPError('https://api.github.com',403,'rate limit',None,None)
        with patch('checker.fetch',side_effect=error) as fetch:
            results=[radar.maintenance_check(source,{},7,blocked) for source in sources]
        fetch.assert_called_once()
        self.assertTrue(all(r['recent'] and r['fallback'] for r in results))
        self.assertTrue(all(r['query_error_category']=='rate_limited' for r in results))
        self.assertTrue(all('HTTP 403' in r['reason'] and '限流' in r['reason'] for r in results))

    def test_history_recovery_skips_query_failure_but_not_explicit_old_date(self):
        source=dict(slot=1,name='Nodes',url='https://raw.githubusercontent.com/public/nodes/main/sub',
                    file_ref=dict(platform='GitHub',project='public/nodes',ref='main',path='sub'))
        updated=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        filtered=dict(finished=radar.now(),audit=[dict(source,status='maintenance_filtered',
                      maintenance=dict(updated_at=None,reason='无法取得订阅文件更新记录，未列入候选'))],
                      slots=[dict(source,mode='auto',status='maintenance_filtered',
                                  maintenance=dict(updated_at=None,reason='无法取得订阅文件更新记录，未列入候选'))])
        confirmed=dict(finished=radar.now(),audit=[dict(source,status='content_checked',
                       maintenance=dict(updated_at=updated,checked_at=radar.now(),
                                        reason='订阅文件有近 7 天更新记录'))],slots=[])
        history=radar.maintenance_history_from_reports([filtered,confirmed])
        self.assertEqual(history[radar.maintenance_key(source)]['updated_at'],updated)
        recovered=radar.maintenance_recovery_sources([filtered,confirmed],history,7)
        self.assertEqual([s['slot'] for s in recovered],[1])
        explicit=dict(finished=radar.now(),audit=[dict(source,status='maintenance_filtered',
                      maintenance=dict(updated_at=None,reason='订阅文件超过 7 天未更新，未列入候选'))],slots=[])
        self.assertEqual(radar.maintenance_history_from_reports([explicit,confirmed]),{})

    def test_daily_files_are_sorted_newest_first(self):
        files=[('daily/v2ray-20260101.txt','',None),('daily/v2ray-20261203.txt','',None)]
        self.assertEqual(sorted(files,key=radar.file_sort_key)[0][0],'daily/v2ray-20261203.txt')

    def test_readme_badges_repositories_and_app_store_are_not_feeds(self):
        for url in ('https://github.com/public/V2ray-Collector/actions/workflows/collector.yml/badge.svg',
                    'https://github.com/YOUR_USERNAME/V2ray-Collector.git',
                    'https://apps.apple.com/app/shadowrocket/id932747118',
                    'https://github.com/public/v2ray',
                    'https://raw.githubusercontent.com/public/v2ray/main/constraints.txt'):
            self.assertIsNone(radar.subscription_link(url),url)
        url='https://github.com/public/nodes/blob/main/subscriptions/v2ray.txt'
        self.assertEqual(radar.subscription_link(url),'https://raw.githubusercontent.com/public/nodes/main/subscriptions/v2ray.txt')
        self.assertEqual(radar.subscription_link('https://feeds.test/api/v1/client/subscribe?token=public'),
                         'https://feeds.test/api/v1/client/subscribe?token=public')
