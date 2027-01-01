"""The Rust matcher's side of app.py, with a stand-in that answers like it."""
import os
import sys
import tempfile
import time
import unittest

import common  # noqa: F401 first, as it sets the settings
import app

FAKE = r'''
import json, sys
for line in sys.stdin:
    j = json.loads(line)
    if 'stop' in j['top']: sys.exit(3)
    out = ({'error': 'bad'} if 'bad' in j['top'] else {'refused': 'nothing overlaps'} if 'other' in j['top'] else
           {'cues': [[1, 2, j['top'], j['bottom']], [3, 4, 'x', '']], 'paired': .5, 'on': 'card', 'seconds': 1})
    print(json.dumps(out), flush=True)
'''


class Matcher(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        fake = self.file('fake.py', FAKE)
        self.m = app.Matcher()
        self.m.command = [sys.executable, fake]
        self.zh = self.file('zh', '你好')

    def tearDown(self):
        if self.m.timer:
            self.m.timer.cancel()
        if self.m.process:
            self.m.idle(self.m.process)
        self.dir.cleanup()

    def file(self, name, text):
        path = os.path.join(self.dir.name, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        return path

    def test_pairs_and_keeps_running(self):
        for _ in range(2):
            self.assertEqual(self.m.merge(self.file('en', 'Hi'), self.zh), ([(1, 2, ['Hi', '你好']), (3, 4, ['x'])], 0.5))
            first = getattr(self, 'first', self.m.process)
            self.assertIs(self.m.process, first)
            self.first = first

    def test_a_refusal_is_not_a_failure(self):
        self.assertEqual(self.m.merge(self.file('en', 'other'), self.zh), ([], 0.0))

    def test_starts_again_after_a_failure(self):
        for text in ('bad', 'stop'):
            with self.assertRaises(RuntimeError):
                self.m.merge(self.file('en', text), self.zh)
            self.assertEqual(self.m.merge(self.file('en', 'Hi'), self.zh)[1], 0.5)

    def test_closes_when_idle(self):
        self.m.IDLE = 0.2
        self.m.merge(self.file('en', 'Hi'), self.zh)
        p = self.m.process
        time.sleep(1)
        self.assertIsNone(self.m.process)
        self.assertIsNotNone(p.poll())


if __name__ == '__main__':
    unittest.main()
