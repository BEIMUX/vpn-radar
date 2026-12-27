import base64,copy,json,tempfile,unittest,urllib.error
from pathlib import Path
from unittest.mock import patch
import batch,checker,prune_custom,slots

class CleanupTests(unittest.TestCase):
    def test_cleanup_preserves_newer_edits_and_other_settings(self):
        source=dict(slot=9,url='https://mine.example/sub',name='Old')
        op=prune_custom.removal(source,9,'unavailable','download failed')
        original=dict(refresh_hours=12,custom_sources=[source,dict(slot=10,url='https://other.example/sub')])
        updated,count=prune_custom.apply_removals(original,[op])
        self.assertEqual(count,1);self.assertEqual(updated['refresh_hours'],12);self.assertEqual(updated['custom_sources'][0]['slot'],10)
        newer=copy.deepcopy(original);newer['custom_sources'][0]['name']='User changed this'
        self.assertEqual(prune_custom.apply_removals(newer,[op]),(newer,0))
    def test_remote_cleanup_rereads_on_sha_conflict_without_overwriting_user_changes(self):
        source=dict(slot=9,url='https://mine.example/sub',name='Old')
        operations=[prune_custom.removal(source,9,'unavailable','failed')];reads=0;writes=[]
        def request(repo,method,payload=None):
            nonlocal reads
            if method=='GET':
                reads+=1;value=source if reads==1 else dict(source,name='New user edit')
                return dict(sha=str(reads),content=base64.b64encode(json.dumps(dict(custom_sources=[value])).encode()).decode())
            writes.append(payload);raise urllib.error.HTTPError('https://api.github.com',409,'Conflict',{},None)
        self.assertEqual(prune_custom.save_remote('BEIMUX/vpn-radar',operations,request),0)
        self.assertEqual(reads,2);self.assertEqual(len(writes),1)
    def test_automatic_content_duplicate_of_custom_is_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);cfg=root/'config.json'
            automatic=[dict(name=f'Auto {i}',url=f'https://s{i}.example/sub') for i in range(9)]
            cfg.write_text(json.dumps(dict(continuous_subscription=True,slots=[{} for _ in range(8)],public_sources=automatic,
                         custom_sources=[dict(slot=9,url='https://alias.example/sub')],max_nodes=1000)))
            def fetch(url,*args):
                origin='https://s0.example/sub' if 'alias.' in url else url
                return 'trojan://'+checker.digest(origin)[:16]+'@example.com:443#Name',{}
            with patch('checker.search_indexes',return_value=[]),patch('checker.fetch',side_effect=fetch),patch('checker.maintenance_check',return_value=dict(recent=True)):
                report=batch.run_job('BEIMUX/vpn-radar',cfg,root/'site'/'data')
            self.assertEqual(report['automatic_count'],8);self.assertEqual(report['custom_count'],1)
            self.assertEqual(report['custom_removed'],[])
            self.assertEqual(len(json.loads(cfg.read_text())['custom_sources']),1)
            urls={s['url'] for s in report['results']}
            self.assertNotIn('https://s0.example/sub',urls)
            self.assertIn('https://s8.example/sub',urls)
            duplicate=next(s for s in report['audit'] if s['url']=='https://s0.example/sub')
            self.assertEqual(duplicate['status'],'duplicate')
    def test_duplicate_url_custom_wins_and_automatic_is_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);cfg=root/'config.json'
            automatic=[dict(name=f'Auto {i}',url=f'https://s{i}.example/sub') for i in range(9)]
            cfg.write_text(json.dumps(dict(continuous_subscription=True,slots=[{} for _ in range(8)],public_sources=automatic,
                         custom_sources=[dict(slot=9,url=automatic[0]['url'])])))
            def fetch(url,*args):return 'trojan://'+checker.digest(url)[:16]+'@example.com:443#Name',{}
            with patch('checker.search_indexes',return_value=[]),patch('checker.fetch',side_effect=fetch) as fetched,patch('checker.maintenance_check',return_value=dict(recent=True)):
                report=batch.run_job('BEIMUX/vpn-radar',cfg,root/'site'/'data')
            self.assertEqual(report['automatic_count'],8);self.assertEqual(report['custom_count'],1)
            self.assertEqual(report['custom_removed'],[])
            urls=[s['url'] for s in report['results']]
            self.assertEqual(urls.count(automatic[0]['url']),1)
            self.assertIn('https://s8.example/sub',urls)
    def test_canonical_address_ignores_fragment_and_default_port(self):
        self.assertEqual(slots.url_key('https://EXAMPLE.com:443/sub#note'),slots.url_key('https://example.com/sub'))
        self.assertNotEqual(slots.url_key('https://example.com/sub?a=1'),slots.url_key('https://example.com/sub?a=2'))
