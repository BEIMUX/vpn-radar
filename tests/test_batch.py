import copy,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import checker,batch

import probe as _probe
_probe.probe_tcp = lambda host, port, timeout=5.0: 10
_probe.probe_udp = lambda host, port, timeout=3.0: 10

class BatchTests(unittest.TestCase):
    def setUp(self):
        checker.STATE=checker.base_state();checker.CANCEL.clear()
        checker.SEEN_URLS=set();checker.SEEN_REPOS=set();checker.SEEN_NODES=set()
        self.folder=tempfile.TemporaryDirectory(prefix='radar-batch-test-')
        self.root=Path(self.folder.name);self.output=self.root/'public';self.config=self.root/'config.json'
        self.config.write_text('{"maintenance_days":7,"max_sources":24,"recheck":false}')
    def tearDown(self):
        self.folder.cleanup();checker.SEEN_URLS.clear();checker.SEEN_REPOS.clear();checker.SEEN_NODES.clear()
    def run_fake(self,count=12,recent=True):
        sources=[dict(name='public '+str(i),url=f'https://example.com/sub{i}',page='https://example.com',
                      node={'password':'NEVER_EXPORT_PRIVATE_NODE'},authorization='NEVER_EXPORT_CREDENTIAL') for i in range(count)]
        def snapshot(source):
            return dict(parse_ok=True,download_ok=True,bytes=100,nodes=1,unsupported=0,format='URI / Base64',
                        started=checker.now(),finished=checker.now()),[checker.digest(source['url'])]
        with patch('checker.discover',return_value=sources),patch('checker.subscription_snapshot',side_effect=snapshot) as fetch, \
             patch('checker.maintenance_check',return_value=dict(recent=recent,updated_at=checker.now(),evidence='文件提交记录',reason='近期更新' if recent else '日期无法确认')):
            report=batch.run_job('BEIMUX/vpn-radar',self.config,self.output)
        return report,fetch.call_count
    def test_eight_results_stop_early_and_private_fields_do_not_export(self):
        report,count=self.run_fake()
        self.assertEqual(count,8);self.assertEqual(len(report['results']),8)
        self.assertEqual(len(report['audit']),8)
        exported=(self.output/'latest.json').read_text()
        self.assertNotIn('NEVER_EXPORT',exported);self.assertNotIn('fingerprints',exported)
        self.assertTrue(all(s['node_online_rate'] is None and s['download_mbps'] is None for s in report['results']))
        self.assertEqual(len(json.loads((self.output/'seen.json').read_text())['urls']),8)
    def test_insufficient_results_do_not_get_padded(self):
        report,count=self.run_fake(count=2)
        self.assertEqual(count,2);self.assertEqual(len(report['results']),2)
        self.assertFalse(report['settings']['recheck'])
    def test_unmaintained_feeds_return_zero(self):
        report,_=self.run_fake(count=3,recent=False)
        self.assertEqual(report['results'],[])
        self.assertTrue(all(s['status']=='maintenance_filtered' for s in report['audit']))
    def test_previously_presented_node_content_does_not_count_as_new(self):
        self.run_fake(count=2)
        second,_=self.run_fake(count=2)
        self.assertEqual(second['results'],[])
        self.assertTrue(all(s['status']=='duplicate' for s in second['audit']))
        self.assertEqual(len(json.loads((self.output/'history.json').read_text())),2)
    def test_failed_new_job_does_not_present_old_results_as_fresh(self):
        self.run_fake(count=2)
        with patch('checker.discover',side_effect=TimeoutError('file check timed out')):
            report=batch.run_job('BEIMUX/vpn-radar',self.config,self.output)
        self.assertEqual(report['status'],'blocked');self.assertEqual(report['results'],[])
        self.assertEqual(json.loads((self.output/'latest.json').read_text())['results'],[])
    def test_settings_validate_without_weakening_default(self):
        self.assertEqual(batch.settings_for({}, {})['maintenance_days'],7)
        self.assertFalse(batch.settings_for({}, {})['recheck'])
        for env in ({'RADAR_INPUT_DAYS':'0'},{'RADAR_INPUT_DAYS':'366'},
                    {'RADAR_INPUT_CANDIDATES':'31'},{'RADAR_INPUT_RECHECK':'1'}):
            with self.assertRaises(ValueError):batch.settings_for({},env)
    def test_own_github_credential_cannot_be_written_to_report(self):
        with patch.dict(os.environ,{'GH_READ_TOKEN':'fake_secret_for_export_test'}):
            with self.assertRaisesRegex(ValueError,'拒绝发布'):
                batch.write_json(self.output/'unsafe.json',{'url':'fake_secret_for_export_test'})
        self.assertFalse((self.output/'unsafe.json').exists())
    def test_seen_url_and_repository_summaries_exclude_discovery(self):
        checker.STATE['sources']=[dict(name='seen',url='https://feeds.test/sub'),
                                  dict(name='repo',url='https://raw.githubusercontent.com/public/nodes/main/sub')]
        checker.SEEN_URLS={checker.digest('https://feeds.test/sub')}
        checker.SEEN_REPOS={checker.digest('public/nodes')}
        with patch('checker.search_indexes',return_value=[]),patch('checker.log'):
            self.assertEqual(checker.discover({'settings':checker.DEFAULTS,'logs':[]}),[])

class CredentialBoundaryTests(unittest.TestCase):
    def test_github_token_only_targets_exact_https_api_host(self):
        with patch.dict(os.environ,{'GH_READ_TOKEN':'fake_github_token'}):
            req=checker.request_for('https://api.github.com/search/repositories?q=public')
            self.assertEqual(req.get_header('Authorization'),'Bearer fake_github_token')
            for url in ('https://raw.githubusercontent.com/public/nodes/main/sub',
                        'https://api.github.com.evil.test/sub','http://api.github.com/sub'):
                self.assertIsNone(checker.request_for(url).get_header('Authorization'))
    def test_redirect_never_forwards_github_token(self):
        with patch.dict(os.environ,{'GH_READ_TOKEN':'fake_github_token'}),patch('checker.safe_url'):
            req=checker.request_for('https://api.github.com/repos/public/nodes')
            redirected=checker.SafeRedirect().redirect_request(req,None,302,'',{},'https://feeds.test/sub')
        self.assertIsNone(redirected.get_header('Authorization'))
    def test_worker_contains_no_server_or_proxy_engine(self):
        for name in ('Engine','probe','free_port','ThreadingHTTPServer','subprocess'):
            self.assertFalse(hasattr(checker,name),name)
    def test_workflow_is_public_standard_runner_with_hourly_due_gate(self):
        import yaml
        workflow=yaml.safe_load((Path(__file__).resolve().parents[1]/'.github/workflows/check.yml').read_text())
        cron=workflow['on']['schedule'][0]['cron'].split()
        self.assertEqual(cron[1:],['*','*','*','*'])
        self.assertEqual(cron[0].split('/')[-1],'5')
        job=workflow['jobs']['check-and-publish']
        self.assertEqual(job['runs-on'],'ubuntu-24.04')
        self.assertEqual(job['timeout-minutes'],15)
        self.assertIn('private == false',job['if'])
        self.assertFalse(workflow['on']['workflow_dispatch']['inputs']['recheck']['default'])
        self.assertEqual(job['needs'],'due')
        self.assertIn("needs.due.outputs.run == 'true'",job['if'])
        self.assertEqual(workflow['jobs']['due']['permissions'],{'contents':'read','id-token':'write'})

    def test_publish_only_workflow_does_not_repeat_checks(self):
        import yaml
        workflow=yaml.safe_load((Path(__file__).resolve().parents[1]/'.github/workflows/publish.yml').read_text())
        self.assertEqual(set(workflow['on']),{'workflow_dispatch'})
        self.assertEqual(workflow['permissions']['contents'],'read')
        job=workflow['jobs']['publish']
        self.assertEqual(job['runs-on'],'ubuntu-24.04')
        self.assertIn('private == false',job['if'])
        self.assertTrue(all('run' not in step for step in job['steps']))
