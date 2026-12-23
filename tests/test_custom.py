import base64,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote,urlsplit
import batch,checker,slots,subscription

import probe as _probe
_probe.probe_tcp = lambda host, port, timeout=5.0: 10
_probe.probe_udp = lambda host, port, timeout=3.0: 10

class CustomSourceTests(unittest.TestCase):
    def test_failed_custom_source_is_deleted_permanently_without_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);config=root/'config.json';output=root/'site'/'data'
            automatic=[dict(name=f'Auto {i}',url=f'https://s{i}.example/sub') for i in range(8)]
            custom=[dict(slot=9,name='My source',url='https://mine.example/a'),dict(slot=10,name='Another source',url='https://mine.example/b')]
            value=dict(continuous_subscription=True,slots=[dict(mode='auto',url='',name='') for _ in range(8)],custom_sources=custom,public_sources=automatic,max_nodes=1000)
            config.write_text(json.dumps(value));failed=False;requests=[]
            def fetch(url,*args):
                requests.append(url)
                if failed and url==custom[0]['url']:raise TimeoutError('subscription temporarily unavailable')
                count=120 if url==custom[0]['url'] else 3
                return '\n'.join(f'trojan://{checker.digest(url)[:8]}node{i}@example.com:443#Name' for i in range(count)),{}
            def maintenance(source,*args):return dict(recent=not source.get('custom'),reason='自添来源维护时间无法确认' if source.get('custom') else '近期更新')
            with patch('checker.search_indexes',return_value=[]),patch('checker.fetch',side_effect=fetch),patch('checker.maintenance_check',side_effect=maintenance):
                first=batch.run_job('BEIMUX/vpn-radar',config,output)
                self.assertEqual(first['automatic_count'],8);self.assertEqual(first['custom_count'],2)
                self.assertEqual(len(first['results']),10);self.assertEqual(first['settings']['max_nodes'],1000)
                self.assertEqual([s['slot'] for s in first['slots']],list(range(1,9)))
                self.assertEqual([s['slot'] for s in first['custom_sources']],[9,10])
                self.assertEqual(first['subscription']['source_count'],10)
                names=[unquote(urlsplit(line).fragment)[0] for line in base64.b64decode((root/'site'/'sub.txt').read_text()).decode().splitlines()]
                self.assertIn('⑨',names);self.assertIn('⑩',names)
                failed=True;second=batch.run_job('BEIMUX/vpn-radar',config,output)
                self.assertEqual(second['automatic_count'],8);self.assertEqual(second['custom_count'],1)
                self.assertEqual(second['custom_sources'][0]['url'],custom[1]['url'])
                self.assertEqual(second['custom_removed'][0]['reason'],'unavailable')
                self.assertEqual(second['custom_sources'][0]['slot'],10)
                self.assertEqual(second['custom_sources'][0]['status'],'content_checked')
                names=[unquote(urlsplit(line).fragment)[0] for line in base64.b64decode((root/'site'/'sub.txt').read_text()).decode().splitlines()]
                self.assertNotIn('⑨',names);self.assertIn('⑩',names)
                self.assertEqual(json.loads(config.read_text())['custom_sources'],custom[1:])
                failed=False;third=batch.run_job('BEIMUX/vpn-radar',config,output)
                self.assertEqual(third['custom_count'],1)
                self.assertEqual(requests.count(custom[0]['url']),2)
                self.assertEqual(third['custom_sources'][0]['slot'],10)
    def test_circled_numbers_above_eight_are_supported_and_reprefix_is_idempotent(self):
        uri='trojan://public@example.com:443#⑨ Name'
        self.assertEqual(slots.circle(9),'⑨');self.assertEqual(slots.circle(20),'⑳')
        self.assertEqual(slots.circle(21),'㉑');self.assertEqual(slots.circle(50),'㊿')
        raw=subscription.prefix_name(uri,21,'a'*64)
        self.assertEqual(unquote(urlsplit(raw).fragment),'㉑ Name')
        self.assertEqual(subscription.prefix_name(raw,21,'a'*64),raw)
    def test_removed_custom_source_is_not_retained_as_old_content(self):
        specs=slots.specs_for({'slots':[{} for _ in range(8)]})
        prior={'sources':[dict(slot=9,custom=True,url='https://mine.example/sub')]}
        self.assertFalse(slots.can_retain(prior,specs,[],[]))
        self.assertTrue(slots.can_retain(prior,specs,[],[dict(slot=9,url='https://mine.example/sub')]))
    def test_duplicate_custom_addresses_or_numbers_rejected(self):
        for values in ([dict(slot=9,url='https://a.example/sub')]*2,
                       [dict(slot=8,url='https://a.example/sub')]):
            with self.assertRaises(ValueError):slots.custom_for({'custom_sources':values})
