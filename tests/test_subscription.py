import base64
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import batch
import checker
import subscription

import probe as _probe
_probe.probe_tcp = lambda host, port, timeout=5.0: 10
_probe.probe_udp = lambda host, port, timeout=3.0: 10


def uri(number=1,server='example.com'):
    return f'trojan://password{number}@{server}:443?sni=example.com&allowInsecure=1#Node{number}'


def entries(*values):
    return subscription.exportable_entries(checker.parse_subscription('\n'.join(values))[0])


class SubscriptionTests(unittest.TestCase):
    def test_native_base64_output_and_cross_source_node_deduplication(self):
        sources=[dict(url='https://a.example/sub'),dict(url='https://b.example/sub')]
        snapshots={sources[0]['url']:entries(uri(1),uri(2)),
                   sources[1]['url']:entries(uri(1).replace('Node1','OtherName'),uri(3))}
        content,count,pool=subscription.combine(sources,snapshots,1000)
        raw=base64.b64decode(content,validate=False).decode()
        self.assertEqual(count,3);self.assertEqual(len(pool),2)
        self.assertTrue(all(line.startswith('trojan://') for line in raw.splitlines()))
        self.assertNotIn('https://a.example/sub',raw)
        self.assertNotIn('allowInsecure',raw)
        self.assertEqual(len(checker.parse_subscription(raw)[0]),3)

    def test_bounded_round_robin_does_not_let_large_source_take_all_slots(self):
        sources=[dict(url='a'),dict(url='b')]
        snapshots={'a':entries(*(uri(i) for i in range(10))), 'b':entries(uri(99))}
        content,count,pool=subscription.combine(sources,snapshots,3)
        self.assertEqual(count,3);self.assertEqual(len(pool),2)
        self.assertIn('password99',base64.b64decode(content).decode())
        # Ordering of a source's input lines cannot randomly rotate the output.
        snapshots['a'].reverse()
        self.assertEqual(subscription.combine(sources,snapshots,3)[0],content)

    def test_1000_node_limit(self):
        content,count,_=subscription.combine([{'url':'a'}],{'a':entries(*(uri(i) for i in range(1100)))},1000)
        self.assertEqual(count,1000)
        self.assertEqual(len(base64.b64decode(content).decode().splitlines()),1000)

    def test_vmess_tls_override_removed_and_transport_preserved(self):
        data=dict(add='example.com',port='443',id='5ba0d936-77c5-4ca8-9e7e-692a0f4f75cb',
                  net='ws',path='/ws',host='cdn.example.com',tls='tls',allowInsecure=True,ps='Name')
        raw='vmess://'+base64.b64encode(json.dumps(data).encode()).decode()
        out=entries(raw)[0]['uri']
        decoded=json.loads(base64.b64decode(out[8:]))
        self.assertNotIn('allowInsecure',decoded);self.assertEqual(decoded['path'],'/ws')
        self.assertEqual(decoded['host'],'cdn.example.com')

    def test_nonexportable_entries_dropped_without_node_dns_or_connections(self):
        with patch('socket.getaddrinfo',side_effect=AssertionError('Must not resolve node hosts')):
            self.assertEqual(entries(uri(1,'127.0.0.1'),uri(2,'192.168.1.1'),uri(3,'localhost'),uri(4,'node.local')),[])
            self.assertEqual(len(entries(uri(5,'public.example.com'))),1)
        yaml='proxies:\n- {type: trojan, server: example.com, port: 443, password: public}'
        self.assertEqual(subscription.exportable_entries(checker.parse_subscription(yaml)[0]),[])

    def test_own_credential_cannot_be_published_in_encoded_password(self):
        secret='test_github_credential_never_publish'
        encoded=base64.b64encode(('aes-128-gcm:'+secret).encode()).decode()
        with patch.dict(os.environ,{'GH_READ_TOKEN':secret}):
            self.assertEqual(entries('ss://'+encoded+'@example.com:443'),[])

    def test_success_replaces_nodes_and_failed_attempt_keeps_last_success(self):
        with tempfile.TemporaryDirectory() as folder:
            site=Path(folder);sources=[dict(name='A',url='https://a.example/sub',file_ref={'ref':'main'})]
            first=subscription.publish(sources,{sources[0]['url']:entries(uri(1))},site,{},1000,'time1','BEIMUX/vpn-radar')
            second=subscription.publish(sources,{sources[0]['url']:entries(uri(2))},site,first,1000,'time2','BEIMUX/vpn-radar')
            raw=base64.b64decode((site/'sub.txt').read_text()).decode()
            self.assertNotIn('password1',raw);self.assertIn('password2',raw)
            before=(site/'sub.txt').read_bytes()
            failed=subscription.publish([],{},site,second,1000,'time3','BEIMUX/vpn-radar')
            self.assertEqual((site/'sub.txt').read_bytes(),before)
            self.assertEqual(failed['status'],'retained')
            self.assertEqual(failed['last_successful_update'],'time2')
            self.assertEqual(failed['last_attempt'],'time3')
            self.assertEqual(failed['sources'],second['sources'])
            self.assertNotIn('password2',json.dumps(second))

    def test_empty_initial_run_does_not_create_fake_subscription(self):
        with tempfile.TemporaryDirectory() as folder:
            site=Path(folder)
            metadata=subscription.publish([],{},site,{},1000,'time1','BEIMUX/vpn-radar')
            self.assertEqual(metadata['status'],'no_data');self.assertFalse((site/'sub.txt').exists())

    def test_snapshot_is_reused_without_an_extra_download_and_stale_cache_is_cleared(self):
        source={'url':'https://a.example/sub'}
        with patch('checker.fetch',return_value=(uri(1),{})) as fetch:
            check,_=checker.subscription_snapshot(source)
            self.assertEqual(check['exportable_nodes'],1)
            subscription.combine([source],checker.VERIFIED_URIS,1000)
            self.assertEqual(fetch.call_count,1)
        with patch('checker.fetch',side_effect=TimeoutError()):checker.subscription_snapshot(source)
        self.assertNotIn(source['url'],checker.VERIFIED_URIS)

    def test_continuous_mode_refreshes_unchanged_pool_instead_of_exhausting_seen_history(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);out=root/'site'/'data';config=root/'config.json'
            config.write_text(json.dumps(dict(maintenance_days=7,max_sources=24,recheck=False,continuous_subscription=True)))
            first_source=dict(name='Pool',url='https://raw.githubusercontent.com/public/nodes/main/sub',
                              discovered_via='GitHub',file_ref=dict(platform='GitHub',project='public/nodes',ref='main',path='sub'))
            def discover(task):
                return copy.deepcopy(checker.STATE['sources'] or [first_source])
            with patch('checker.discover',side_effect=discover),patch('checker.fetch',return_value=(uri(1),{})) as fetch, \
                 patch('checker.maintenance_check',return_value=dict(recent=True,updated_at=checker.now())):
                first=batch.run_job('BEIMUX/vpn-radar',config,out)
                second=batch.run_job('BEIMUX/vpn-radar',config,out)
            self.assertEqual(fetch.call_count,2)
            self.assertEqual(first['subscription']['node_count'],1)
            self.assertEqual(second['subscription']['node_count'],1)
            self.assertEqual(second['results'][0]['file_ref'],first_source['file_ref'])
            self.assertEqual(second['subscription']['status'],'updated')

    def test_manual_pool_preserves_exact_file_reference_and_dead_dns_fails_individually(self):
        source=dict(name='Pool',url='https://raw.githubusercontent.com/public/nodes/branch/path/sub',
                    discovered_via='GitHub',file_ref=dict(platform='GitHub',project='public/nodes',ref='branch/path',path='sub'))
        checker.STATE=checker.base_state();checker.STATE['sources']=[source]
        checker.SEEN_URLS=set();checker.SEEN_REPOS=set()
        with patch('checker.search_indexes',return_value=[]),patch('checker.log'):
            result=checker.discover({'settings':checker.DEFAULTS,'logs':[]})
        self.assertEqual(result[0]['file_ref']['ref'],'branch/path')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);config=root/'config.json'
            config.write_text(json.dumps(dict(continuous_subscription=True,public_sources=[dict(name='Dead',url='https://dead.example/sub')])))
            with patch('checker.discover',return_value=[]),patch('checker.safe_url',side_effect=AssertionError('No load-time DNS')):
                report=batch.run_job('BEIMUX/vpn-radar',config,root/'site'/'data')
            self.assertEqual(report['subscription']['status'],'no_data')

    def test_new_settings_are_strict_and_capped(self):
        for config in ({'max_nodes':0},{'max_nodes':5001},{'continuous_subscription':'true'}):
            with self.assertRaises(ValueError):batch.settings_for(config,{})
