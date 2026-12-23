import os
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import probe


def entry(fp, name, kind='vless'):
    return dict(uri=f'{kind}://x@203.0.113.7:443#{name}', fingerprint=fp, name=name,
                node=dict(type=kind, server='203.0.113.7', port=443))


class RegionTests(unittest.TestCase):
    def test_mainland_excluded_hk_tw_kept(self):
        cases = {
            '🇨🇳 中国大陆 01': 'mainland', 'CN Shanghai': 'mainland',
            '上海节点': 'mainland', '[CN] node': 'mainland',
            'China Beijing': 'mainland', '🇭🇰 香港 01': 'hk_tw_mo',
            '中国香港': 'hk_tw_mo', 'China Hong Kong': 'hk_tw_mo',
            '🇹🇼 台湾台北': 'hk_tw_mo', 'TW-01': 'hk_tw_mo',
            '澳门 Macao': 'hk_tw_mo', '🇯🇵 JP Tokyo': 'other',
            'US VLESS-36': 'other', 'node-01': 'other',
        }
        for name, expected in cases.items():
            self.assertEqual(probe.classify_region(name), expected, name)


class ProbeTests(unittest.TestCase):
    def test_e2e_pass_slow_fail_and_region_filtering(self):
        entries = [entry('a' * 64, '🇯🇵 JP 01'), entry('b' * 64, '🇺🇸 US 01'),
                   entry('c' * 64, '🇩🇪 DE 01'), entry('d' * 64, '🇨🇳 上海 01'),
                   entry('e' * 64, '🇭🇰 香港 01')]
        outcomes = {'a' * 64: (420, ''), 'b' * 64: (4500, ''),
                    'c' * 64: (None, 'tls_handshake_failed'), 'e' * 64: (300, '')}
        seen = []
        def fake_tester(to_test, workers=48):
            seen.extend(e['fingerprint'] for e in to_test)
            return outcomes
        filtered, report = probe.probe_snapshots({'u': entries}, ['u'], e2e_tester=fake_tester)
        self.assertNotIn('d' * 64, seen)  # mainland excluded before testing
        self.assertEqual(sorted(e['fingerprint'] for e in filtered['u']), ['a' * 64, 'e' * 64])
        self.assertEqual((report['candidates'], report['tested'], report['passed'],
                          report['slow'], report['failed'], report['excluded_mainland']),
                         (5, 4, 2, 1, 1, 1))
        self.assertEqual((report['hk_tw_mo_candidates'], report['hk_tw_mo_passed']), (1, 1))
        self.assertEqual(report['median_ms'], 360)
        self.assertEqual(report['failure_reasons'],
                         {'e2e_delay_over_3000ms': 1, 'tls_handshake_failed': 1})

    def test_repeat_failure_and_empty_streak(self):
        previous = dict(empty_streak=2, results=[dict(fingerprint='a' * 64, status='fail')])
        fake = lambda to_test, workers=48: {'a' * 64: (None, 'e2e_timeout')}
        _, report = probe.probe_snapshots({'u': [entry('a' * 64, 'JP')]}, ['u'],
                                          previous, e2e_tester=fake)
        self.assertEqual(report['repeat_failures'], 1)
        self.assertEqual(report['new_failures'], 0)
        self.assertEqual(report['empty_streak'], 3)
        self.assertIn('未发布空订阅', report['alert'])

    def test_build_proxy_pins_ip_and_keeps_sni(self):
        e = dict(fingerprint='f' * 64, uri='trojan://pw@example.com:443#x',
                 node=dict(type='trojan', server='example.com', port=443, password='pw'))
        with patch.object(probe, 'resolve_global',
                          return_value=(socket.AF_INET, ('203.0.113.9', 443))):
            proxy = probe.build_proxy(e)
        self.assertEqual(proxy['server'], '203.0.113.9')
        self.assertEqual(proxy['sni'], 'example.com')
        self.assertFalse(proxy['skip-cert-verify'])

    def test_build_proxy_rejects_plugin_and_private(self):
        e = dict(fingerprint='f' * 64, uri='ss://x@203.0.113.7:8388#x',
                 node=dict(type='ss', server='203.0.113.7', port=8388,
                           cipher='aes-128-gcm', password='pw', plugin='obfs'))
        with self.assertRaises(ValueError):
            probe.build_proxy(e)
        with self.assertRaises(OSError):
            probe.resolve_global('127.0.0.1', 443, socket.SOCK_STREAM)


@unittest.skipUnless(os.environ.get('MIHOMO_BIN'), 'mihomo kernel not available')
class MihomoIntegrationTests(unittest.TestCase):
    """Real kernel: a local shadowsocks server must pass with the right
    password and fail with a wrong one (port open in both cases)."""

    def test_good_credentials_pass_bad_credentials_fail(self):
        binary = os.environ['MIHOMO_BIN']
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        with tempfile.TemporaryDirectory() as folder:
            workdir = Path(folder)
            cfg = workdir / 'server.yaml'
            cfg.write_text(
                'mixed-port: 0\nallow-lan: false\nmode: global\nlog-level: silent\n'
                'dns:\n  enable: true\n  nameserver: [8.8.8.8, 1.1.1.1]\n'
                'listeners:\n'
                '  - name: ss-in\n    type: shadowsocks\n    listen: 127.0.0.1\n'
                f'    port: {port}\n    cipher: aes-128-gcm\n'
                '    password: correct-horse\n    udp: true\n'
                'rules:\n  - MATCH,DIRECT\n', encoding='utf-8')
            proc = subprocess.Popen([binary, '-d', str(workdir), '-f', str(cfg)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    env=dict(os.environ, HOME=str(workdir)))
            try:
                deadline = time.monotonic() + 15
                while True:
                    try:
                        with socket.create_connection(('127.0.0.1', port), timeout=1):
                            break
                    except OSError:
                        if time.monotonic() > deadline or proc.poll() is not None:
                            self.fail('local shadowsocks server did not start')
                        time.sleep(0.2)
                def make(fp, password):
                    return dict(fingerprint=fp, name='local-test',
                                uri=f'ss://x@127.0.0.1:{port}#local',
                                node=dict(type='ss', server='127.0.0.1', port=port,
                                          cipher='aes-128-gcm', password=password))
                with patch.dict(os.environ, {'RADAR_PROBE_ALLOW_PRIVATE': '1'}):
                    outcomes = probe.e2e_test([make('a' * 64, 'correct-horse'),
                                               make('b' * 64, 'wrong-password')])
                self.assertIsNotNone(outcomes['a' * 64][0], outcomes)
                self.assertIsNone(outcomes['b' * 64][0], outcomes)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()


if __name__ == '__main__':
    unittest.main()
