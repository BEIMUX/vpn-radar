import json, unittest
from unittest.mock import patch
import checker, slots


def repo(i):
    return ('GitHub', '英文', {'full_name': f'owner{i}/nodes', 'html_url': f'https://github.com/owner{i}/nodes',
                               'default_branch': 'main', 'pushed_at': checker.now()})


class ScanAndMarkTests(unittest.TestCase):
    def setUp(self):
        self.old_state = checker.STATE
        checker.STATE = checker.base_state()
        self.addCleanup(lambda: setattr(checker, 'STATE', self.old_state))

    def discover(self, repos, marks=None, manual=None):
        checker.STATE['source_marks'] = marks or []
        checker.STATE['sources'] = manual or []
        checker.STATE['slot_specs'] = None
        def files(platform, r):
            name = r['full_name']
            return [('sub.txt', f'https://raw.githubusercontent.com/{name}/main/sub.txt', 100)]
        task = {'settings': {**checker.DEFAULTS, 'max_sources': 24}, 'logs': []}
        with patch('checker.search_indexes', return_value=iter(repos)), \
             patch('checker.project_files', side_effect=files), patch('checker.log'):
            return checker.discover(task), task

    def test_scan_limit_is_100_projects(self):
        sources, task = self.discover([repo(i) for i in range(150)])
        self.assertEqual(task['discovery']['scanned_projects'], 100)
        self.assertEqual(task['discovery']['scan_limit'], 100)
        self.assertEqual(len(sources), 100)

    def test_bad_mark_excludes_source_and_mirror(self):
        marks = [{'url': 'https://cdn.jsdelivr.net/gh/owner1/nodes@main/sub.txt',
                  'name': 'bad', 'repo': 'owner1/nodes', 'mark': 'bad'}]
        sources, _ = self.discover([repo(0), repo(1), repo(2)], marks=marks)
        urls = [s['url'] for s in sources]
        self.assertNotIn('https://raw.githubusercontent.com/owner1/nodes/main/sub.txt', urls)
        self.assertEqual(len(urls), 2)

    def test_bad_mark_project_does_not_occupy_scan_quota(self):
        marks = [{'url': 'https://raw.githubusercontent.com/owner0/nodes/main/sub.txt',
                  'name': 'bad', 'repo': 'owner0/nodes', 'mark': 'bad'}]
        sources, task = self.discover([repo(i) for i in range(150)], marks=marks)
        self.assertEqual(task['discovery']['scanned_projects'], 100)
        self.assertNotIn('https://raw.githubusercontent.com/owner0/nodes/main/sub.txt',
                         [s['url'] for s in sources])
        # Cancelling the mark lets the source back into the candidate pool.
        sources, _ = self.discover([repo(0), repo(1)])
        self.assertIn('https://raw.githubusercontent.com/owner0/nodes/main/sub.txt',
                      [s['url'] for s in sources])

    def test_good_mark_is_protected_first_not_pushed_out(self):
        marks = [{'url': 'https://raw.githubusercontent.com/owner5/nodes/main/sub.txt',
                  'name': 'good', 'repo': 'owner5/nodes', 'mark': 'good'}]
        sources, _ = self.discover([repo(i) for i in range(10)], marks=marks)
        self.assertEqual(sources[0]['url'],
                         'https://raw.githubusercontent.com/owner5/nodes/main/sub.txt')
        self.assertEqual(sources[0]['mark'], 'good')

    def test_good_mark_duplicating_custom_survives_discovery(self):
        # Same file as a custom feed: unmarked candidates are skipped at
        # discovery, a good-marked one is kept (protection first). A
        # different file in the same repository carries no mark: marks are
        # per file URL, not per repository.
        custom = [dict(name='我的来源⑫', url='https://raw.githubusercontent.com/owner1/nodes/main/only_vless.txt',
                       slot=12, pinned=True, custom=True)]
        marks = [{'url': 'https://raw.githubusercontent.com/owner1/nodes/main/only_vless.txt',
                  'name': 'good', 'repo': 'owner1/nodes', 'mark': 'good'}]
        manual = custom + [dict(name='good', url='https://raw.githubusercontent.com/owner1/nodes/main/only_vless.txt',
                                repo='owner1/nodes', mark='good'),
                           dict(name='other-file', url='https://raw.githubusercontent.com/owner1/nodes/main/ru_youtube.txt',
                                repo='owner1/nodes')]
        sources, _ = self.discover([], marks=marks, manual=manual)
        kept = [s for s in sources if not s.get('custom')]
        self.assertEqual([s['name'] for s in kept], ['good', 'other-file'])
        self.assertEqual(kept[0]['mark'], 'good')
        self.assertIsNone(kept[1]['mark'])
        # Without the good mark the duplicate is skipped as before.
        sources, _ = self.discover([], manual=manual)
        self.assertEqual([s['name'] for s in sources if not s.get('custom')], ['other-file'])

    def test_custom_source_unaffected_by_bad_mark(self):
        custom = [dict(name='mine', url='https://raw.githubusercontent.com/owner1/nodes/main/sub.txt',
                       slot=9, pinned=True, custom=True)]
        marks = [{'url': 'https://raw.githubusercontent.com/owner1/nodes/main/sub.txt',
                  'name': 'bad', 'repo': 'owner1/nodes', 'mark': 'bad'}]
        sources, _ = self.discover([repo(0), repo(1)], marks=marks, manual=custom)
        kept = [s for s in sources if s.get('custom')]
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]['slot'], 9)

    def test_marks_validation(self):
        self.assertEqual(slots.marks_for({}), [])
        good = slots.marks_for({'source_marks': [
            {'url': 'https://a.example/sub', 'name': 'A', 'repo': '', 'mark': 'good'}]})
        self.assertEqual(good[0]['mark'], 'good')
        with self.assertRaises(ValueError):
            slots.marks_for({'source_marks': [
                {'url': 'https://a.example/sub', 'mark': 'maybe'}]})


if __name__ == '__main__':
    unittest.main()
