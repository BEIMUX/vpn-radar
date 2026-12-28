import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import batch,checker

class SourcePriorityTests(unittest.TestCase):
    def test_over_limit_source_never_fills_vacancy_on_search_deadline(self):
        with patch('checker.check_cancel',side_effect=[None,TimeoutError('search time budget')]):
            report,_=self.run_sources([201,1])
        self.assertEqual(report['status'],'blocked')
        self.assertEqual(len(report['results']),0)
        self.assertEqual(report['audit'][0]['status'],'source_too_large')
    def run_sources(self,counts,max_sources=24,pinned=None,limit=None):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        root=Path(folder.name);config=root/'config.json'
        specs=[dict(mode='auto',url='',name='') for _ in range(8)]
        sources=[dict(name='Source '+str(i),url=f'https://s{i}.example/sub',page='https://example.com') for i in range(len(counts))]
        if pinned is not None:
            specs[2]=dict(mode='pinned',url=sources[pinned]['url'],name='My pinned source')
            sources[pinned].update(pinned=True,slot=3)
        settings=dict(continuous_subscription=True,slots=specs,max_sources=max_sources,recheck=False)
        if limit is not None:settings['automatic_source_max_nodes']=limit
        config.write_text(json.dumps(settings))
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
        self.assertTrue(all(s['total_nodes']<=200 for s in report['results']))
        self.assertEqual(len(calls),16)
        self.assertTrue(all(s['selection_priority']=='preferred' for s in report['results']))
        self.assertEqual(len({s['slot'] for s in report['results']}),8)
        self.assertEqual(sum(s['status']=='source_too_large' for s in report['audit']),8)
    def test_limit_boundary_200_selected_201_excluded_without_backup_fill(self):
        report,calls=self.run_sources([900,600,500,400,300,201,200,150,99,1],max_sources=10)
        sizes=[s['total_nodes'] for s in report['results']]
        self.assertEqual(len(calls),10);self.assertEqual(sorted(sizes),[1,99,150,200])
        self.assertEqual(report['settings']['automatic_source_max_nodes'],200)
        self.assertEqual(report['automatic_gap']['selected'],4)
        self.assertEqual(report['automatic_gap']['failures']['source_too_large'],6)
        self.assertIn('超过自动来源单条节点上限',report['automatic_gap']['reason'])
        self.assertTrue(all(s['node_online_rate'] is None for s in report['results']))
    def test_configured_limit_changes_selection(self):
        report,_=self.run_sources([150]+[10]*7,limit=100)
        self.assertEqual(report['automatic_count'],7)
        self.assertNotIn(150,[s['total_nodes'] for s in report['results']])
        report,_=self.run_sources([150]+[10]*7,limit=200)
        self.assertEqual(report['automatic_count'],8)
        self.assertIn(150,[s['total_nodes'] for s in report['results']])
    def test_invalid_limit_rejected_and_old_config_defaults_200(self):
        self.assertEqual(batch.settings_for({}, {})['automatic_source_max_nodes'],200)
        self.assertEqual(batch.settings_for({'preferred_source_max_nodes':100}, {})['automatic_source_max_nodes'],200)
        for value in (9,2001,200.5,'abc',True):
            with self.assertRaises(ValueError):
                batch.settings_for({'automatic_source_max_nodes':value}, {})
    def test_manual_pin_is_preserved_even_if_it_exceeds_automatic_limit(self):
        report,_=self.run_sources([400]+[10]*8,pinned=0)
        pinned=next(s for s in report['results'] if s.get('pinned'))
        self.assertEqual(pinned['slot'],3);self.assertEqual(pinned['total_nodes'],400)
        self.assertEqual(pinned['selection_priority'],'pinned')
        self.assertEqual(len(report['results']),8)
    def run_pool(self,urls,fetch,maintenance=None,max_sources=24,custom=None,marks=None):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        root=Path(folder.name);config=root/'config.json'
        specs=[dict(mode='auto',url='',name='') for _ in range(8)]
        config.write_text(json.dumps(dict(continuous_subscription=True,slots=specs,max_sources=max_sources,
                                          recheck=False,custom_sources=custom or [],source_marks=marks or [],
                                          public_sources=[dict(name='Pool '+str(i),url=url) for i,url in enumerate(urls)])))
        with patch('checker.search_indexes',return_value=[]),patch('checker.fetch',side_effect=fetch), \
             patch('checker.maintenance_check',side_effect=maintenance or (lambda *a,**k:dict(recent=True))):
            return batch.run_job('BEIMUX/vpn-radar',config,root/'site'/'data')
    def test_failed_front_sources_refill_beyond_attempt_setting(self):
        urls=[f'https://bad{i}.example/sub' for i in range(20)]+[f'https://good{i}.example/sub' for i in range(8)]
        def fetch(url,*args):
            if 'bad' in url:raise TimeoutError('download failed')
            return 'trojan://'+checker.digest(url)[:16]+'@example.com:443#Node',{}
        report=self.run_pool(urls,fetch)
        self.assertEqual(report['automatic_count'],8)
        self.assertTrue(all('good' in s['url'] for s in report['results']))
        self.assertIsNone(report['automatic_gap'])
    def test_maintenance_filtered_sources_refill_same_run(self):
        urls=[f'https://old{i}.example/sub' for i in range(6)]+[f'https://new{i}.example/sub' for i in range(8)]
        def fetch(url,*args):
            return 'trojan://'+checker.digest(url)[:16]+'@example.com:443#Node',{}
        def maintenance(source,*args,**kwargs):
            return dict(recent='new' in source['url'],reason='超过 7 天未更新')
        report=self.run_pool(urls,fetch,maintenance)
        self.assertEqual(report['automatic_count'],8)
        self.assertTrue(all('new' in s['url'] for s in report['results']))
    def test_insufficient_pool_reports_gap_honestly(self):
        urls=[f'https://only{i}.example/sub' for i in range(3)]
        def fetch(url,*args):
            return 'trojan://'+checker.digest(url)[:16]+'@example.com:443#Node',{}
        report=self.run_pool(urls,fetch)
        self.assertEqual(report['automatic_count'],3)
        self.assertEqual(report['automatic_gap']['selected'],3)
        self.assertIn('候选池已用完',report['automatic_gap']['reason'])
    def test_same_repository_file_via_mirror_duplicates_custom(self):
        custom=[dict(slot=9,url='https://cdn.jsdelivr.net/gh/owner/repo@main/sub.txt')]
        urls=['https://raw.githubusercontent.com/owner/repo/main/sub.txt']+[f'https://good{i}.example/sub' for i in range(8)]
        def fetch(url,*args):
            return 'trojan://'+checker.digest(url)[:16]+'@example.com:443#Node',{}
        report=self.run_pool(urls,fetch,custom=custom)
        self.assertEqual(report['automatic_count'],8);self.assertEqual(report['custom_count'],1)
        self.assertNotIn(urls[0],{s['url'] for s in report['results']})
    def test_highly_overlapping_automatic_content_duplicates_custom(self):
        custom=[dict(slot=9,url='https://mine.example/sub')]
        urls=['https://overlap.example/sub']+[f'https://good{i}.example/sub' for i in range(8)]
        def lines(prefix,count):
            return '\n'.join(f'trojan://{prefix}{n}@example.com:443#Node' for n in range(count))
        def fetch(url,*args):
            if 'mine.' in url:return lines('shared',10),{}
            if 'overlap.' in url:return lines('shared',6)+'\n'+lines('own',4),{}
            return 'trojan://'+checker.digest(url)[:16]+'@example.com:443#Node',{}
        report=self.run_pool(urls,fetch,custom=custom)
        self.assertEqual(report['automatic_count'],8);self.assertEqual(report['custom_count'],1)
        self.assertNotIn(urls[0],{s['url'] for s in report['results']})
        duplicate=next(s for s in report['audit'] if s['url']==urls[0])
        self.assertEqual(duplicate['status'],'duplicate');self.assertIn('自添来源',duplicate['reason'])
    def test_good_marked_mirror_duplicate_of_custom_is_kept_with_note(self):
        # Good-mark protection outranks custom dedup: the same repository
        # file via a mirror stays in the automatic eight, with a note naming
        # the custom feed and the overlap figures.
        custom=[dict(slot=12,name='我的来源⑫',url='https://cdn.jsdelivr.net/gh/owner/repo@main/sub.txt')]
        urls=['https://raw.githubusercontent.com/owner/repo/main/sub.txt']+[f'https://good{i}.example/sub' for i in range(7)]
        marks=[dict(url=urls[0],name='liked',repo='owner/repo',mark='good')]
        def fetch(url,*args):
            if 'owner/repo' in url:
                return '\n'.join(f'trojan://shared{n}@example.com:443#Node' for n in range(10)),{}
            return 'trojan://'+checker.digest(url)[:16]+'@example.com:443#Node',{}
        report=self.run_pool(urls,fetch,custom=custom,marks=marks)
        self.assertEqual(report['automatic_count'],8);self.assertEqual(report['custom_count'],1)
        kept=next(s for s in report['results'] if s['url']==urls[0])
        self.assertEqual(kept['mark'],'good')
        note=kept['custom_overlap_notes'][0]
        self.assertEqual(note['custom_name'],'我的来源⑫');self.assertEqual(note['custom_slot'],12)
        self.assertTrue(note['same_file'])
        self.assertEqual((note['overlap_nodes'],note['source_nodes'],note['custom_nodes']),(10,10,10))
        self.assertEqual(note['overlap_ratio_of_custom'],1.0)
        self.assertEqual(note['overlap_ratio_of_source'],1.0)
        self.assertIn('我的来源⑫',kept['reason']);self.assertIn('因标记好用保留',kept['reason'])
        slot=next(s for s in report['slots'] if s.get('url')==urls[0])
        self.assertEqual(slot['custom_overlap_notes'][0]['custom_name'],'我的来源⑫')
    def test_good_marked_same_url_as_custom_is_kept(self):
        custom=[dict(slot=9,name='mine',url='https://same.example/sub')]
        urls=['https://same.example/sub']+[f'https://good{i}.example/sub' for i in range(7)]
        marks=[dict(url=urls[0],name='liked',repo='',mark='good')]
        def fetch(url,*args):
            if 'same.' in url:
                return '\n'.join(f'trojan://shared{n}@example.com:443#Node' for n in range(4)),{}
            return 'trojan://'+checker.digest(url)[:16]+'@example.com:443#Node',{}
        report=self.run_pool(urls,fetch,custom=custom,marks=marks)
        self.assertEqual(report['automatic_count'],8);self.assertEqual(report['custom_count'],1)
        kept=[s for s in report['results'] if s['url']==urls[0]]
        self.assertEqual(len(kept),2)
        self.assertEqual({bool(s.get('custom')) for s in kept},{True,False})
    def test_good_marked_high_overlap_kept_and_each_custom_listed(self):
        custom=[dict(slot=9,name='自添甲',url='https://mine-a.example/sub'),
                dict(slot=10,name='自添乙',url='https://mine-b.example/sub')]
        urls=['https://overlap.example/sub']+[f'https://good{i}.example/sub' for i in range(7)]
        marks=[dict(url=urls[0],name='liked',repo='',mark='good')]
        def lines(prefix,count):
            return '\n'.join(f'trojan://{prefix}{n}@example.com:443#Node' for n in range(count))
        def fetch(url,*args):
            if 'mine-a.' in url:return lines('shared',10),{}
            if 'mine-b.' in url:return lines('shared',8)+'\n'+lines('bonly',2),{}
            if 'overlap.' in url:return lines('shared',6)+'\n'+lines('own',4),{}
            return 'trojan://'+checker.digest(url)[:16]+'@example.com:443#Node',{}
        report=self.run_pool(urls,fetch,custom=custom,marks=marks)
        self.assertEqual(report['automatic_count'],8);self.assertEqual(report['custom_count'],2)
        kept=next(s for s in report['results'] if s['url']==urls[0])
        notes={n['custom_name']:n for n in kept['custom_overlap_notes']}
        self.assertEqual(set(notes),{'自添甲','自添乙'})
        self.assertEqual(notes['自添甲']['overlap_nodes'],6)
        self.assertEqual(notes['自添甲']['overlap_ratio_of_custom'],0.6)
        self.assertEqual(notes['自添甲']['overlap_ratio_of_source'],0.6)
        self.assertFalse(notes['自添甲']['same_file'])
        self.assertIn('自添甲',kept['reason']);self.assertIn('自添乙',kept['reason'])
    def test_good_marked_fetch_failure_keeps_mark_and_refills(self):
        custom=[dict(slot=9,name='mine',url='https://mine.example/sub')]
        urls=['https://liked.example/sub']+[f'https://good{i}.example/sub' for i in range(8)]
        marks=[dict(url=urls[0],name='liked',repo='',mark='good')]
        def fetch(url,*args):
            if 'liked.' in url:raise TimeoutError('download failed')
            return 'trojan://'+checker.digest(url)[:16]+'@example.com:443#Node',{}
        report=self.run_pool(urls,fetch,custom=custom,marks=marks)
        self.assertEqual(report['automatic_count'],8);self.assertEqual(report['custom_count'],1)
        failed=next(s for s in report['audit'] if s['url']==urls[0])
        self.assertEqual(failed['status'],'check_failed');self.assertEqual(failed['mark'],'good')
    def test_custom_overlapping_custom_gets_note_and_both_kept(self):
        custom=[dict(slot=12,name='我的来源⑫',url='https://mine.example/sub'),
                dict(slot=13,name='splatedk/only_vless',url='https://liked.example/sub')]
        urls=[f'https://good{i}.example/sub' for i in range(8)]
        def lines(prefix,count):
            return '\n'.join(f'trojan://{prefix}{n}@example.com:443#Node' for n in range(count))
        def fetch(url,*args):
            if 'mine.' in url:return lines('shared',10),{}
            if 'liked.' in url:return lines('shared',5)+'\n'+lines('own',5),{}
            return 'trojan://'+checker.digest(url)[:16]+'@example.com:443#Node',{}
        report=self.run_pool(urls,fetch,custom=custom)
        self.assertEqual(report['automatic_count'],8);self.assertEqual(report['custom_count'],2)
        liked=next(s for s in report['custom_sources'] if s['slot']==13)
        note=liked['custom_overlap_notes'][0]
        self.assertEqual(note['custom_name'],'我的来源⑫')
        self.assertEqual(note['overlap_nodes'],5)
        self.assertEqual(note['overlap_ratio_of_custom'],0.5)
        self.assertEqual(note['overlap_ratio_of_source'],0.5)
    def test_existing_large_pool_does_not_steal_small_sources_slot(self):
        # The main priority cases also verify all resulting slot assignments are unique.
        report,_=self.run_sources([300]*8+[20,30])
        self.assertEqual(len(report['results']),2)
        self.assertEqual(len({s['slot'] for s in report['results']}),2)
        self.assertEqual(sum(s['total_nodes']<=200 for s in report['results']),2)

    def test_custom_source_over_limit_is_not_restricted(self):
        custom=[dict(slot=9,url='https://mine.example/sub')]
        urls=[f'https://good{i}.example/sub' for i in range(8)]
        def fetch(url,*args):
            if 'mine.' in url:
                return '\n'.join(f'trojan://mine{n}@example.com:443#Node' for n in range(300)),{}
            return 'trojan://'+checker.digest(url)[:16]+'@example.com:443#Node',{}
        report=self.run_pool(urls,fetch,custom=custom)
        self.assertEqual(report['automatic_count'],8);self.assertEqual(report['custom_count'],1)
        mine=next(s for s in report['results'] if s.get('custom'))
        self.assertEqual(mine['total_nodes'],300)
