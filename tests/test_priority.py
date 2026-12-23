import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import batch,checker

import probe as _probe
_probe.probe_tcp = lambda host, port, timeout=5.0: 10
_probe.probe_udp = lambda host, port, timeout=3.0: 10

class SourcePriorityTests(unittest.TestCase):
    def test_checked_large_backup_survives_search_deadline(self):
        with patch('checker.check_cancel',side_effect=[None,TimeoutError('search time budget')]):
            report,_=self.run_sources([101,1])
        self.assertEqual(report['status'],'blocked')
        self.assertEqual(len(report['results']),1)
        self.assertEqual(report['results'][0]['total_nodes'],101)
        self.assertEqual(report['results'][0]['selection_priority'],'backup')
    def run_sources(self,counts,max_sources=24,pinned=None):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        root=Path(folder.name);config=root/'config.json'
        specs=[dict(mode='auto',url='',name='') for _ in range(8)]
        sources=[dict(name='Source '+str(i),url=f'https://s{i}.example/sub',page='https://example.com') for i in range(len(counts))]
        if pinned is not None:
            specs[2]=dict(mode='pinned',url=sources[pinned]['url'],name='My pinned source')
            sources[pinned].update(pinned=True,slot=3)
        config.write_text(json.dumps(dict(continuous_subscription=True,slots=specs,max_sources=max_sources,recheck=False)))
        calls=[]
        def fetch(url,*args):
            calls.append(url);number=int(url.split('//s')[1].split('.')[0])
            return '\n'.join(f'trojan://source{number}node{n}@example.com:443#Node' for n in range(counts[number])),{}
        with patch('checker.discover',return_value=sources),patch('checker.fetch',side_effect=fetch),patch('checker.maintenance_check',return_value=dict(recent=True)):
            report=batch.run_job('BEIMUX/vpn-radar',config,root/'site'/'data')
        return report,calls
    def test_large_feeds_found_first_cannot_crowd_out_later_small_feeds(self):
        report,calls=self.run_sources([300,400,500,600,700,800,900,1000]+[100,99,80,40,20,10,5,1])
        self.assertEqual(len(report['results']),8)
        self.assertTrue(all(s['total_nodes']<=100 for s in report['results']))
        self.assertEqual(len(calls),16)
        self.assertTrue(all(s['selection_priority']=='preferred' for s in report['results']))
        self.assertEqual(len({s['slot'] for s in report['results']}),8)
        self.assertEqual(sum(s['status']=='large_backup' for s in report['audit']),8)
    def test_large_feeds_only_fill_vacancies_after_small_feeds_are_exhausted(self):
        report,calls=self.run_sources([900,600,500,400,300,200,101,150,99,1],max_sources=10)
        sizes=[s['total_nodes'] for s in report['results']]
        self.assertEqual(len(calls),10);self.assertEqual(len(sizes),8)
        self.assertIn(99,sizes);self.assertIn(1,sizes)
        self.assertNotIn(900,sizes);self.assertNotIn(600,sizes)
        self.assertEqual(sum(s['selection_priority']=='backup' for s in report['results']),6)
        self.assertTrue(all(s['node_online_rate'] is None for s in report['results']))
    def test_manual_pin_is_preserved_even_if_it_has_over_100_nodes(self):
        report,_=self.run_sources([400]+[10]*8,pinned=0)
        pinned=next(s for s in report['results'] if s.get('pinned'))
        self.assertEqual(pinned['slot'],3);self.assertEqual(pinned['total_nodes'],400)
        self.assertEqual(pinned['selection_priority'],'pinned')
        self.assertEqual(len(report['results']),8)
    def test_existing_large_pool_does_not_steal_small_sources_slot(self):
        # The main priority cases also verify all resulting slot assignments are unique.
        report,_=self.run_sources([300]*8+[20,30])
        self.assertEqual(len({s['slot'] for s in report['results']}),8)
        self.assertEqual(sum(s['total_nodes']<=100 for s in report['results']),2)
