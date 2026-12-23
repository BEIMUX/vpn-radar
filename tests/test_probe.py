import socket
import unittest
from unittest.mock import patch
import probe


def entry(fp, kind='vless', server='203.0.113.7', port=443):
    return dict(uri=f'{kind}://x@{server}:{port}#Node{fp}', fingerprint=fp,
                node=dict(type=kind, server=server, port=port))


class ProbeTests(unittest.TestCase):
    def test_pass_slow_fail_classification_and_filtering(self):
        entries = [entry('a' * 64, port=443), entry('b' * 64, port=8443), entry('c' * 64, port=9443)]
        def fake(host, port, timeout=5.0):
            if port == 443:
                return 120
            if port == 8443:
                return 3500
            raise ConnectionRefusedError()
        with patch.object(probe, 'probe_tcp', side_effect=fake):
            filtered, report = probe.probe_snapshots({'u': entries}, ['u'])
        self.assertEqual([e['fingerprint'] for e in filtered['u']], ['a' * 64])
        self.assertEqual((report['passed'], report['slow'], report['failed']), (1, 1, 1))
        by_fp = {r['fingerprint']: r for r in report['results']}
        self.assertEqual(by_fp['b' * 64]['status'], 'slow')
        self.assertEqual(by_fp['c' * 64]['reason'], 'connection_refused')

    def test_repeat_failure_and_empty_streak(self):
        previous = dict(empty_streak=2, results=[dict(fingerprint='a' * 64, status='fail')])
        with patch.object(probe, 'probe_tcp', side_effect=socket.timeout):
            _, report = probe.probe_snapshots({'u': [entry('a' * 64)]}, ['u'], previous)
        self.assertEqual(report['repeat_failures'], 1)
        self.assertEqual(report['new_failures'], 0)
        self.assertEqual(report['empty_streak'], 3)
        self.assertIn('未发布空订阅', report['alert'])

    def test_non_global_address_rejected(self):
        with self.assertRaises(OSError):
            probe.resolve_global('127.0.0.1', 443, socket.SOCK_STREAM)


if __name__ == '__main__':
    unittest.main()
