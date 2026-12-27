import base64,copy,json,tempfile,unittest
from datetime import datetime,timezone,timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote,urlsplit
import batch,checker,schedule,slots,subscription

class SlotTests(unittest.TestCase):
    def specs(self):return [{'mode':'auto','url':'','name':''} for _ in range(8)]
    def test_strict_eight_slots_and_public_url_syntax(self):
        for config in ({'slots':[]},{'slots':[{}]*9},{'slots':[{'mode':'pinned','url':''}]*8},
                       {'slots':[{'mode':'auto','url':'https://user:pass@example.com/sub'}]+[{}]*7}):
            with self.assertRaises(ValueError):slots.specs_for(config)
        self.assertEqual([s['slot'] for s in slots.specs_for({'slots':self.specs()})],list(range(1,9)))
    def test_pinned_url_wins_over_auto_pool_and_shared_repo_survives_deletion(self):
        spec=slots.specs_for({'slots':self.specs()});spec[1].update(mode='pinned',url='https://a.example/sub')
        pool=[{'slot':1,'name':'A','url':'https://a.example/sub','repo':'shared/repo'},
              {'slot':3,'name':'C','url':'https://a.example/other','repo':'shared/repo'}]
        seeds=slots.seed_sources(spec,pool,[{'url':'https://a.example/deleted','repo':'shared/repo'}])
        self.assertEqual([s['slot'] for s in seeds],[2,3])
        self.assertTrue(seeds[0]['pinned'])
    def test_prefixes_use_original_slots_even_with_gaps_and_do_not_change_fingerprints(self):
        a='trojan://public@example.com:443#Old';b='vmess://'+base64.b64encode(json.dumps(dict(add='example.com',port=443,id='5ba0d936-77c5-4ca8-9e7e-692a0f4f75cb',ps='Old VMess')).encode()).decode()
        for raw,number in ((a,3),(b,8)):
            entry=subscription.exportable_entries(checker.parse_subscription(raw)[0])[0]
            renamed=subscription.prefix_name(raw,number,entry['fingerprint'])
            renamed=subscription.prefix_name(renamed,number,entry['fingerprint'])
            normalized=checker.parse_subscription(renamed)[0][0]
            self.assertEqual(normalized['fingerprint'],entry['fingerprint'])
            if number==3:name=unquote(urlsplit(renamed).fragment)
            else:name=json.loads(base64.b64decode(renamed[8:]))['ps']
            self.assertEqual(name[0],slots.CIRCLES[number-1]);self.assertEqual(name.count(name[0]),1)
    def test_delete_refill_pin_persistence_and_failed_pin_never_stolen(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);output=root/'site'/'data';output.mkdir(parents=True);cfg=root/'config.json'
            pool=[dict(slot=i,name=f'Source {i}',url=f'https://s{i}.example/sub',repo='') for i in range(1,9)]
            (output/'subscription.json').write_text(json.dumps(dict(sources=pool,node_count=8,last_attempt='2026-01-01T00:00:00+00:00')))
            config=dict(continuous_subscription=True,maintenance_days=7,max_sources=24,recheck=False,slots=self.specs(),
                        excluded_sources=[dict(url=pool[2]['url'],repo='')],public_sources=[dict(name='Refill',url='https://refill.example/sub')])
            config['slots'][4]=dict(mode='pinned',url='https://manual.example/sub',name='My custom feed')
            cfg.write_text(json.dumps(config))
            requests=[];fail_manual=False
            def fetch(url,*args):
                requests.append(url)
                if fail_manual and 'manual.' in url:raise TimeoutError('manual source offline')
                return f'trojan://{checker.digest(url)[:16]}@example.com:443#Public',{}
            def maintenance(source,*args):return dict(recent='manual.' not in source['url'],reason='日期不明' if 'manual.' in source['url'] else '近期更新')
            with patch('checker.search_indexes',return_value=[]),patch('checker.fetch',side_effect=fetch),patch('checker.maintenance_check',side_effect=maintenance):
                first=batch.run_job('BEIMUX/vpn-radar',cfg,output)
                self.assertEqual(len(first['results']),8)
                self.assertEqual(first['slots'][2]['url'],'https://refill.example/sub')
                self.assertEqual(first['slots'][4]['url'],'https://manual.example/sub')
                self.assertEqual(first['slots'][4]['mode'],'pinned')
                self.assertEqual(first['slots'][4]['status'],'content_checked')
                self.assertEqual(first['slots'][6]['url'],pool[6]['url'])
                self.assertNotIn(pool[2]['url'],requests)
                requests.clear();second=batch.run_job('BEIMUX/vpn-radar',cfg,output)
                self.assertEqual(second['slots'][4]['url'],'https://manual.example/sub')
                self.assertIn('https://manual.example/sub',requests)
                lines=base64.b64decode((root/'site'/'sub.txt').read_text()).decode().splitlines()
                self.assertEqual({unquote(urlsplit(line).fragment)[0] for line in lines},set(slots.CIRCLES))
                fail_manual=True;third=batch.run_job('BEIMUX/vpn-radar',cfg,output)
                self.assertEqual(third['slots'][4]['url'],'https://manual.example/sub')
                self.assertEqual(third['slots'][4]['status'],'check_failed')
                self.assertTrue(all(s['slot']!=5 for s in third['results']))
                self.assertEqual(len(third['results']),7)
    def test_filtered_slot_recovers_from_published_history_on_query_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);output=root/'site'/'data';output.mkdir(parents=True);cfg=root/'config.json'
            github=dict(slot=1,name='GitHub feed',url='https://raw.githubusercontent.com/public/nodes/main/sub',
                        page='https://github.com/public/nodes',repo='public/nodes',discovered_via='GitHub',
                        file_ref=dict(platform='GitHub',project='public/nodes',ref='main',path='sub'),custom=False)
            gitlab=dict(slot=6,name='GitLab feed',url='https://gitlab.com/public/nodes/-/raw/main/sub.txt',
                        page='https://gitlab.com/public/nodes',repo='gitlab.com/public/nodes',discovered_via='GitLab',
                        file_ref=dict(platform='GitLab',project='public/nodes',ref='main',path='sub.txt'),custom=False)
            updated=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
            confirmed=(datetime.now(timezone.utc)-timedelta(hours=12)).isoformat()
            filtered_maintenance=dict(updated_at=None,checked_at=checker.now(),recent=False,
                                      reason='无法取得订阅文件更新记录，未列入候选')
            latest=dict(id='latest',finished=checker.now(),
                        audit=[dict(github,status='maintenance_filtered',maintenance=filtered_maintenance)],
                        results=[],slots=[dict(github,mode='auto',status='maintenance_filtered',
                                               maintenance=filtered_maintenance)])
            older=dict(id='older',finished=confirmed,
                       audit=[dict(github,status='content_checked',
                                   maintenance=dict(updated_at=updated,checked_at=confirmed,recent=True,
                                                    reason='订阅文件有近 7 天更新记录'))],
                       results=[],slots=[])
            (output/'latest.json').write_text(json.dumps(latest))
            (output/'history.json').write_text(json.dumps([latest,older]))
            (output/'subscription.json').write_text(json.dumps(
                dict(sources=[gitlab],node_count=1,last_attempt=checker.now())))
            config=dict(continuous_subscription=True,maintenance_days=7,max_sources=24,recheck=False,
                        slots=self.specs(),excluded_sources=[],public_sources=[])
            cfg.write_text(json.dumps(config))
            def snapshot(source):
                raw=f'trojan://password{source["slot"]}@example.com:443#Node{source["slot"]}'
                entries=subscription.exportable_entries(checker.parse_subscription(raw)[0])
                checker.VERIFIED_URIS[source['url']]=entries
                return (dict(parse_ok=True,download_ok=True,bytes=len(raw),nodes=1,unsupported=0,
                             format='URI / Base64',started=checker.now(),finished=checker.now()),
                        [entries[0]['fingerprint']])
            def fetch(url,*args):
                if 'api.github.com' in url:
                    raise checker.urllib.error.HTTPError(url,500,'server error',None,None)
                return json.dumps([{'committed_date':checker.now()}]),{}
            with patch('checker.discover',side_effect=lambda task:copy.deepcopy(checker.STATE['sources'])), \
                 patch('checker.subscription_snapshot',side_effect=snapshot), \
                 patch('checker.fetch',side_effect=fetch):
                report=batch.run_job('BEIMUX/vpn-radar',cfg,output)
            self.assertEqual([s['slot'] for s in report['results']],[1,6])
            retained=report['results'][0]
            self.assertTrue(retained['maintenance']['fallback'])
            self.assertEqual(retained['maintenance']['updated_at'],updated)
            self.assertEqual(retained['maintenance']['last_confirmed_at'],confirmed)
            self.assertIn('沿用上次确认的更新时间',retained['maintenance']['reason'])
            self.assertEqual(report['subscription']['source_count'],2)
            state=json.loads((output/'maintenance-history.json').read_text())
            record=state[checker.maintenance_key(github)]
            self.assertEqual(record['updated_at'],updated)
            self.assertEqual(record['confirmed_at'],confirmed)

    def test_explicit_delete_with_no_new_content_clears_old_feed(self):
        spec=slots.specs_for({'slots':self.specs()})
        prior=dict(sources=[dict(slot=1,url='https://old.example/sub')],node_count=1)
        self.assertFalse(slots.can_retain(prior,spec,[dict(url='https://old.example/sub',repo='')]))
        spec[0].update(mode='pinned',url='https://new.example/sub')
        self.assertFalse(slots.can_retain(prior,spec,[]))
        with tempfile.TemporaryDirectory() as folder:
            site=Path(folder);(site/'sub.txt').write_text('OLD')
            meta=subscription.publish([],{},site,prior,1000,'now','BEIMUX/vpn-radar',retain_previous=False)
            self.assertEqual(meta['status'],'no_data');self.assertFalse((site/'sub.txt').exists())
    def test_deleted_repo_cannot_return_as_a_different_auto_file(self):
        checker.STATE=checker.base_state();checker.SEEN_URLS=set();checker.SEEN_REPOS=set()
        checker.STATE['excluded_sources']=[dict(url='https://raw.githubusercontent.com/a/nodes/main/old.txt',repo='a/nodes')]
        checker.STATE['sources']=[dict(name='alias',url='https://raw.githubusercontent.com/a/nodes/main/sub.txt')]
        with patch('checker.search_indexes',return_value=[]),patch('checker.log'):
            self.assertEqual(checker.discover(dict(settings=checker.DEFAULTS,logs=[])),[])

class ScheduleTests(unittest.TestCase):
    def test_interval_disabled_and_manual_run(self):
        now=datetime(2026,12,4,0,0,tzinfo=timezone.utc)
        prior={'last_attempt':(now-timedelta(hours=5)).isoformat()}
        self.assertFalse(schedule.is_due({'refresh_hours':6},prior,now,'schedule'))
        self.assertTrue(schedule.is_due({'refresh_hours':3},prior,now,'schedule'))
        self.assertFalse(schedule.is_due({'refresh_enabled':False},prior,now,'schedule'))
        self.assertTrue(schedule.is_due({'refresh_enabled':False},prior,now,'push'))
        self.assertTrue(schedule.is_due({}, {},now,'schedule'))
    def test_invalid_schedule_rejected(self):
        for config in ({'refresh_hours':0},{'refresh_hours':169},{'refresh_hours':1.5},{'refresh_hours':True},{'refresh_enabled':'false'}):
            with self.assertRaises(ValueError):schedule.refresh_settings(config)
