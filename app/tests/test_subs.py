import os
import tempfile
import unittest

import subs


def names(*files):
    return [(s.lang, sorted(s.flags), s.number) for s in subs.sidecars('/x/A (2001).mkv', list(files))]


def srt(*texts, step=2000):
    return subs.cues(subs.to_srt([(i * step, i * step + 1500, list(t)) for i, t in enumerate(texts)]))


class Names(unittest.TestCase):
    def test_languages(self):
        for tag, want in {'en': 'en', 'eng': 'en', 'zh': 'zh', 'zh-hans': 'zh', 'chi': 'zh', 'hans-zh': 'zh', 'zh-hant': 'zh-hant',
                          'pt-BR': 'pt', 'nb': 'no', 'jpn': 'ja', 'en-zh': 'en-zh', 'zh-en': 'zh-en', 'fr-fr': '', 'pt-br': 'pt', 'director': ''}.items():
            self.assertEqual(subs.language(tag), want, tag)

    def test_sidecars(self):
        self.assertEqual(names('A (2001).en.srt'), [('en', [], '')])
        self.assertEqual(names('A (2001).en.forced.srt'), [('en', ['forced'], '')])
        self.assertEqual(names('A (2001).zh.sdh.srt'), [('zh', ['sdh'], '')])
        self.assertEqual(names('A (2001).hans.zh.srt'), [('zh', [], '')])
        self.assertEqual(names('A (2001).br.pt.srt'), [('pt', [], '')])
        self.assertEqual(names('A (2001).1.en.srt'), [('en', [], '1')])
        self.assertEqual(names('A (2001).hi.srt'), [('hi', [], '')])
        self.assertEqual(names('A (2001).en.hi.srt'), [('en', ['sdh'], '')])
        self.assertEqual(names('A (2001).srt'), [('', [], '')])
        self.assertEqual(names('A (2001).en-zh.srt'), [('en-zh', [], '')])
        self.assertEqual(names('A (2001).en-zh.en+zh.srt'), [('en-zh', [], '')])

    def test_other_videos_do_not_match(self):
        self.assertEqual(names('A (2001) 2.en.srt', 'A.en.srt', 'A (2001).nfo'), [])

    def test_best(self):
        s = subs.sidecars('/x/A.mkv', ['A.eng.srt', 'A.en.sdh.srt', 'A.en.forced.srt', 'A.1.en.srt', 'A.en.srt'])
        self.assertTrue(subs.best(s, 'en').path.endswith('A.en.srt'))
        s = subs.sidecars('/x/A.mkv', ['A.en.forced.srt', 'A.1.en.srt'])
        self.assertIsNone(subs.best(s, 'en'))
        self.assertIsNone(subs.best(subs.sidecars('/x/A.mkv', ['A.en-zh.srt']), 'zh'))

    def test_pair(self):
        self.assertEqual(subs.pair_name('zh', 'en'), 'zh-en')
        self.assertEqual(subs.pair_name('en', 'de'), 'en-de')
        self.assertEqual(subs.pair_path('/x/A.mkv', 'fr', 'en'), '/x/A.fr-en.fr+en.srt')
        self.assertEqual(subs.pair_path('/x/A.b.mkv'), '/x/A.b.en-zh.en+zh.srt')


class Text(unittest.TestCase):
    def test_cues(self):
        c = subs.cues('1\n00:00:01,000 --> 00:00:02,500\nHello\n\n2\n00:00:03,000 --> 00:00:04,000\n1984\n\n3\n00:00:05,000 --> 00:00:06,000\nEnd')
        self.assertEqual([x[2] for x in c], [['Hello'], ['1984'], ['End']])
        self.assertEqual(c[0][:2], (1000, 2500))

    def test_no_blank_line_between(self):
        c = subs.cues('1\n00:00:01,000 --> 00:00:02,000\nHello\n2\n00:00:03,000 --> 00:00:04,000\nThere')
        self.assertEqual([x[2] for x in c], [['Hello'], ['There']])

    def test_encodings(self):
        with tempfile.TemporaryDirectory() as d:
            for enc in ('utf-8', 'utf-8-sig', 'utf-16', 'gb18030'):
                p = os.path.join(d, enc)
                with open(p, 'wb') as f:
                    f.write('你好\r\nHi'.encode(enc))
                self.assertEqual(subs.read_text(p), '你好\nHi', enc)

    def test_dual(self):
        both = srt(*[('你好吗', 'How are you?')] * 20)
        self.assertEqual([c[2] for c in subs.split_dual(both)], [['你好吗']] * 20)

    def test_dual_on_one_line(self):
        for line, want in {"别碰我 Don't touch me.": '别碰我', '是的 Yes.': '是的', '我是 John': '我是 John', '你好 - Hello there': '你好',
                           '我叫 John Smith 你呢': '我叫 John Smith 你呢', '<i>走吧 Let us go</i>': '走吧', '别碰我': '别碰我'}.items():
            self.assertEqual(subs.chinese_part(line), want)
        got = subs.split_dual(srt(*[("请告诉他 Uh, tell him", 'that we have gifts')] * 20))
        self.assertEqual(got[0][2], ['请告诉他'])

    def test_not_dual(self):
        self.assertIsNone(subs.split_dual(srt(*[('我叫 John Smith',)] * 20)))
        self.assertIsNone(subs.split_dual(srt(*[('你好吗',)] * 20)))
        self.assertIsNone(subs.split_dual(srt(*[('How are you?',)] * 20)))
        self.assertIsNone(subs.split_dual(srt(*([('你好', 'Hi')] * 5 + [('你好',)] * 15))))

    def test_dual_keeps_chinese_only_cues(self):
        got = subs.split_dual(srt(*([('你好', 'Hi there')] * 15 + [('字幕组',)] * 5 + [('Credits',)])))
        self.assertEqual(len(got), 20)

    def test_english(self):
        self.assertGreater(subs.looks_english(srt(*[('What is this?',), ('I told you.',)] * 10)), 0.9)
        for text in ('Was ist das? In der Tat.', 'No lo sé, no.', 'Não, eu do que no we.', 'Dat is of we in was.', 'No, in effetti me.', 'To do we me on.'):
            self.assertLess(subs.looks_english(srt(*[(text,)] * 10)), 0.1, text)
        self.assertEqual(subs.looks_english(srt(*[('你好吗',)] * 10)), 0)


class Merge(unittest.TestCase):
    def test_same(self):
        en, zh = srt(('Hello', 'there'), ('Bye',)), srt(('你好',), ('再见',))
        self.assertTrue(subs.same_timing(en, zh))
        self.assertEqual([c[2] for c in subs.merge_same(en, zh)], [['Hello there', '你好'], ['Bye', '再见']])

    def test_different(self):
        self.assertFalse(subs.same_timing(srt(*[('a',)] * 10), srt(*[('b',)] * 10, step=2100)))
        self.assertFalse(subs.same_timing(srt(*[('a',)] * 10), srt(*[('b',)] * 30)))
        self.assertFalse(subs.same_timing([], []))


    def test_by_time(self):
        en = [(1000, 3000, ['One']), (3100, 5000, ['two', 'three.']), (6000, 8000, ['Four']), (9000, 9500, ['Alone'])]
        zh = [(1100, 5100, ['一二三']), (6200, 7900, ['四'])]
        out, share = subs.merge_by_time(en, zh)
        self.assertEqual(out, [(1000, 5000, ['One two three.', '一二三']), (6000, 8000, ['Four', '四']), (9000, 9500, ['Alone'])])
        self.assertAlmostEqual(share, 5 / 6)

    def test_by_time_loses_nothing(self):
        en, zh = srt(*[(f'e{i}',) for i in range(50)]), srt(*[(f'z{i}',) for i in range(40)], step=2300)
        text = ' '.join(' '.join(c[2]) for c in subs.merge_by_time(en, zh)[0]).split()
        self.assertEqual(sorted(text), sorted([f'e{i}' for i in range(50)] + [f'z{i}' for i in range(40)]))

    def test_by_time_other_cut(self):
        en, zh = srt(*[('a',)] * 30), [(a + 90000, b + 90000, t) for a, b, t in srt(*[('b',)] * 30)]
        self.assertLess(subs.merge_by_time(en, zh)[1], 0.1)
        self.assertEqual(subs.merge_by_time([], zh), ([], 0.0))


class Chinese(unittest.TestCase):
    def test_looks_chinese(self):
        self.assertEqual(subs.looks_chinese(srt(('你好',), ('我不知道',))), 1)
        for text in ("Don't touch me.", 'Has sido una carga', 'ÃÚÊÞÏ ÈÃä Úáíß', '目的は金か。'):
            self.assertEqual(subs.looks_chinese(srt((text,))), 0, text)


class Dates(unittest.TestCase):
    H = 3600

    def test_verdicts(self):
        v, h = subs.verdict, self.H
        self.assertEqual(v(100 * h, 90 * h, 50 * h, False), 'keep')
        self.assertEqual(v(99.5 * h, 100 * h, 50 * h, False), 'keep')     # Within the leeway
        self.assertEqual(v(60 * h, 100 * h, 50 * h, False), 'touch')      # Made after the import, then transcoded
        self.assertEqual(v(10 * h, 100 * h, 50 * h, True), 'touch')       # Came with the video
        self.assertEqual(v(10 * h, 100 * h, 50 * h, False), 'stale')      # Older than the import
        self.assertEqual(v(10 * h, 100 * h, None, False), 'unknown')


if __name__ == '__main__':
    unittest.main()
