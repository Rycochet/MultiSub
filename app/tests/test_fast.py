import os
import sys
import tempfile
import textwrap
import time
import unittest


import common  # noqa: F401 first, as it sets the settings
import app
import fast

FAKE = textwrap.dedent('''
    import json, sys
    for line in sys.stdin:
        q = json.loads(line)
        if 'Die.' in q['lines']:
            sys.exit(3)
        print(json.dumps({'error': 'full'} if 'Fail.' in q['lines'] else {'lines': ['\\u4f60\\u597d\\u5417' + str(len(q['lines'])) for _ in q['lines']]}), flush=True)
''')


class Chinese(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = self.dir.name
        app.STATE = f'{root}/state.db'
        self.db = app.connect()
        os.makedirs(f'{root}/models/en-zh')
        with open(f'{root}/fake.py', 'w') as f:
            f.write(FAKE)
        self.slept, self.asked = [], []
        self.swap(app, FAST_MODELS=f'{root}/models', BACKLOG=True, translate=lambda t, lang: self.asked.append((t, lang)) or '你是谁',
                  fast_model=app.Fast(), copied=lambda *a: None)
        app.fast_model.command = [sys.executable, f'{root}/fake.py']
        self.swap(app.time, sleep=self.slept.append)
        self.swap(app, model_can=app.SOURCES)
        self.addCleanup(self.dir.cleanup)
        self.addCleanup(self.db.close)
        self.addCleanup(self.stop)

    def swap(self, where, **new):
        for k, v in new.items():
            self.addCleanup(setattr, where, k, getattr(where, k))
            setattr(where, k, v)

    def stop(self):
        if app.fast_model.timer:
            app.fast_model.timer.cancel()
        if app.fast_model.process:
            app.fast_model.close(app.fast_model.process)

    def film(self, name, prio, *lines, tag='en'):
        video = f'{self.dir.name}/{name}.mkv'
        open(video, 'w').close()
        with open(f'{self.dir.name}/{name}.{tag}.srt', 'w', encoding='utf-8') as f:
            f.write(app.subs.to_srt([(i * 2000, i * 2000 + 1000, [t]) for i, t in enumerate(lines or ('What?', 'Where are you?', 'Here.', 'What?'))]))
        app.add(self.db, video, 'zh', prio)
        return video

    def chinese(self, video):
        path = video[:-4] + '.zh-hans.srt'
        return [c[2][0] for c in app.subs.cues(app.subs.read_text(path))] if os.path.exists(path) else None

    def jobs(self, video):
        return dict(self.db.execute('select kind, prio from jobs where path=?', (video,)).fetchall())

    def test_old_library_is_fast_and_new_is_better(self):
        old, new = self.film('Old', app.OLD_ZH), self.film('New', app.NEW)
        self.assertTrue(app.fast_step(self.db))
        self.assertEqual(self.chinese(old), ['你好吗3'] * 4)  # All at once, the repeat only once
        self.assertEqual((self.asked, self.chinese(new)), ([], None))
        self.assertFalse(app.fast_step(self.db))
        self.assertTrue(app.model_step(self.db))
        self.assertEqual(self.chinese(new), ['你是谁'] * 4)
        self.assertEqual(self.asked[0], ('What?', 'Chinese'))
        self.assertEqual(self.jobs(old), {'merge': app.OLD_ZH})
        self.assertEqual(set(self.jobs(new)), {'merge', 'refresh'})
        self.assertEqual([n.split(',')[0] for n, in self.db.execute("select note from actions where action='translated' order by id")],
                         ['fast', app.MODEL])

    def test_chosen_ones_go_first_in_the_old_library(self):
        later, first = self.film('Later', app.OLD_ZH), self.film('First', app.FIRST)
        app.fast_step(self.db)
        self.assertTrue(self.chinese(first) and not self.chinese(later))

    def test_new_video_gets_the_fast_one_when_the_model_fails(self):
        new = self.film('New', app.NEW)

        def fail(*a):
            raise OSError('away')
        app.translate = fail
        with self.assertLogs(level='WARNING'):
            app.model_step(self.db)
        self.assertEqual(self.chinese(new), ['你好吗3'] * 4)
        app.model_can = set()
        new = self.film('Newer', app.NEW)
        app.chinese_step(self.db, True)
        self.assertEqual(self.chinese(new), ['你好吗3'] * 4)

    def test_failing_waits_longer_and_keeps_the_queue(self):
        for i, line in enumerate(('Fail.', 'Die.', 'Fail.')):
            self.film(f'Bad{i}', app.OLD_ZH, line, 'One more.', 'And more.')
        good = self.film('Good', app.OLD_ZH)
        with self.assertLogs(level='ERROR'):
            for _ in range(3):
                app.fast_step(self.db)
        self.assertEqual(self.slept, [60, 120, 180])
        self.assertEqual(self.db.execute("select count(*), sum(tries) from jobs where kind='zh'").fetchone(), (4, 3))
        app.fast_step(self.db)  # A new one is started after it stopped
        self.assertTrue(self.chinese(good))
        self.assertEqual(app.fast_model.failed, 0)

    def test_never_overwrites(self):
        video = self.film('Old', app.OLD_ZH)
        with open(video[:-4] + '.zh.srt', 'w', encoding='utf-8') as f:
            f.write(app.subs.to_srt([(0, 1000, ['我的'])]))
        app.fast_step(self.db)
        self.assertIsNone(self.chinese(video))
        self.assertEqual(self.jobs(video), {})

    def test_foreign_only_goes_to_english_first(self):
        video = self.film('Old', app.OLD_ZH, '違うか', '目的は金か', '何だ', tag='jpn')
        app.fast_step(self.db)
        self.assertEqual(self.jobs(video), {'en': app.OLD_ZH})
        self.assertIsNone(self.chinese(video))

    def test_without_the_fast_one_the_model_does_all(self):
        os.rmdir(f'{app.FAST_MODELS}/en-zh')
        old, new = self.film('Old', app.OLD_ZH), self.film('New', app.NEW)
        self.assertEqual(app.route('zh'), 'model')
        self.assertFalse(app.fast_step(self.db))
        app.model_step(self.db)
        self.assertTrue(self.chinese(new) and not self.chinese(old))
        app.model_step(self.db)
        self.assertEqual(self.chinese(old), ['你是谁'] * 4)
        self.film('Older', app.OLD_ZH)
        app.model_can = set()  # Nothing can: the queue is kept
        self.assertFalse(app.model_step(self.db) or app.fast_step(self.db))
        self.assertIn(('zh',), self.db.execute('select kind from jobs').fetchall())

    def test_model_failing_without_the_fast_one_is_tried_again(self):
        os.rmdir(f'{app.FAST_MODELS}/en-zh')
        video = self.film('New', app.NEW)
        app.translate = lambda *a: 1 / 0
        with self.assertLogs(level='ERROR'):
            app.model_step(self.db)
        self.assertEqual(self.db.execute('select tries from jobs where path=?', (video,)).fetchone(), (1,))

    def test_old_library_can_be_off(self):
        app.BACKLOG = False
        self.film('Old', app.OLD_ZH)
        self.assertFalse(app.fast_step(self.db))

    def test_wrong_number_of_lines(self):
        video = self.film('Old', app.OLD_ZH)
        self.swap(app.fast_model, translate=lambda ts, lang: ts[1:])
        with self.assertLogs(level='ERROR'):
            app.fast_step(self.db)
        self.assertIsNone(self.chinese(video))

    def test_ending(self):
        for text, made, want in (('Who?', '谁', '谁?'), ('Wait...', '等等', '等等...'), ('and then', '然后.', '然后'), ('Yes.', '是的', '是的'),
                                 ('Yes.', '是的.', '是的.'), ('Go!', '走！', '走！'), ('"Go!"', '"走"', '"走"'), ('well', '嗯...', '嗯...'), ('What?', '', '')):
            self.assertEqual(fast.ending(text, made), want, text)

    def test_sentences(self):
        self.assertEqual(fast.sentences('No. I was 3.5 miles away! OK'), ['No.', 'I was 3.5 miles away!', 'OK'])
        self.assertEqual(fast.sentences(' '), [' '])


if __name__ == '__main__':
    unittest.main()
