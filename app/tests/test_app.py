import io
import os
import tempfile
import unittest


import common  # noqa: F401 first, as it sets the settings
import app


class English(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        app.STATE = f'{self.dir.name}/state.db'
        self.db = app.connect()
        self.video = f'{self.dir.name}/Film (2000).mkv'
        open(self.video, 'w').close()
        self.was, self.asked = app.to_english, []
        app.to_english = lambda t: self.asked.append(t) or "You and I don't know."

    def tearDown(self):
        app.to_english = self.was
        self.db.close()
        self.dir.cleanup()

    def sub(self, tag, *lines):
        with open(f'{self.dir.name}/Film (2000).{tag}.srt', 'w', encoding='utf-8') as f:
            f.write(app.subs.to_srt([(i * 2000, i * 2000 + 1000, [t]) for i, t in enumerate(lines)]))

    def kinds(self):
        return {k for k, in self.db.execute('select kind from jobs')}

    def test_foreign_goes_through_english(self):
        self.sub('jpn', '違うか', '目的は金か', '違うか')
        app.queue_new(self.db, self.video)
        self.assertEqual(self.kinds(), {'en'})
        self.assertTrue(app.english_step(self.db))
        self.assertEqual(self.kinds(), {'zh', 'ask:pt', 'ask:it', 'merge', 'refresh'})
        self.assertEqual(self.asked, ['違うか', '目的は金か'])  # The repeat isn't asked twice
        made = app.subs.cues(app.subs.read_text(f'{self.dir.name}/Film (2000).en.srt'))
        self.assertEqual([c[:2] for c in made], [(0, 1000), (2000, 3000), (4000, 5000)])

    def test_failure_is_tried_again(self):
        self.sub('jpn', '違うか')
        app.add(self.db, self.video, 'en', app.NEW)
        app.to_english = lambda t: 1 / 0
        with self.assertLogs(level='ERROR'):
            app.english_step(self.db)
        self.assertEqual(self.db.execute("select tries from jobs where kind='en'").fetchone(), (1,))
        self.assertFalse(os.path.exists(f'{self.dir.name}/Film (2000).en.srt'))

    def test_endless_line_is_left_out(self):
        was, app.to_english = app.ask_model, self.was
        self.addCleanup(setattr, app, 'ask_model', was)

        def model(prompt, text=b'token repeat limit reached'):
            if 'はぁ' in prompt:
                raise app.urllib.error.HTTPError('', 500, '', {}, io.BytesIO(text))
            return {'response': "You and I don't know."}
        app.ask_model = model
        self.sub('jpn', '違うか', 'はぁはぁはぁ', '目的は金か')
        self.assertIsNone(app.english_video(self.db, self.video))
        self.assertEqual(len(app.subs.cues(app.subs.read_text(f'{self.dir.name}/Film (2000).en.srt'))), 2)
        app.ask_model = lambda p: model(p, b'out of memory')
        self.assertRaises(app.urllib.error.HTTPError, app.to_english, 'はぁ')

    def test_never_overwrites_english(self):
        self.sub('jpn', '違うか')
        self.sub('en', 'Mine.')
        self.assertIsNone(app.english_video(self.db, self.video))
        self.assertEqual(self.asked, [])

    def test_made_up_english_is_not_a_source(self):
        self.sub('jpn', 'What are you doing there?')
        self.assertEqual(app.english_video(self.db, self.video), 'nothing to translate from')

    def test_only_mismatches_are_logged_once(self):
        log = f'{self.dir.name}/not-matched.tsv'
        zh, en = ['我不知道', '你好吗'] * 5, ['What are you doing?', "I don't know."] * 5
        self.sub('zh', *zh)
        self.sub('en', *en)
        self.assertIsNone(app.merge_video(self.db, self.video))
        self.assertFalse(os.path.exists(log))
        os.unlink(f'{self.dir.name}/Film (2000).en-zh.en+zh.srt')
        with open(f'{self.dir.name}/Film (2000).zh.srt', 'w', encoding='utf-8') as f:
            f.write(app.subs.to_srt([(i * 2000 + 90000, i * 2000 + 91000, [t]) for i, t in enumerate(zh)]))
        was, app.matcher.merge = app.matcher.merge, lambda a, b: ([], 0.1)
        try:
            for _ in range(2):
                self.assertIn('different cuts', app.merge_video(self.db, self.video))
        finally:
            app.matcher.merge = was
        with open(log, encoding='utf-8') as f:
            lines = f.read().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[1].startswith('0%'))


def track(kind, lang, index=0, title='', codec='hdmv_pgs_subtitle', **flags):
    return {'index': index, 'codec_type': kind, 'codec_name': codec, 'tags': {'language': lang, 'title': title}, 'disposition': flags}


class Messages(unittest.TestCase):
    def test_emby_form_and_json(self):
        body = '{"Event": "playback.start", "Item": {"Path": "/data/tv/a.mkv"}}'
        form = f'--x\r\nContent-Disposition: form-data; name="data"\r\n\r\n{body}\r\n--x--\r\n'.encode()
        for kind, raw in (('multipart/form-data; boundary=x', form), ('application/json', body.encode())):
            self.assertEqual(app.players.read('/emby', kind, raw), ('playback.start', '/data/tv/a.mkv'))

    def test_plex_with_picture(self):
        was, app.players.plex_file = app.players.plex_file, lambda key: f'/data/movies/{key}.mkv'
        self.addCleanup(setattr, app.players, 'plex_file', was)
        for event, kind, path in (('media.play', 'movie', '/data/movies/5.mkv'), ('media.stop', 'movie', None), ('library.new', 'show', None)):
            raw = (b'--x\r\nContent-Disposition: form-data; name="payload"\r\nContent-Type: application/json\r\n\r\n'
                   + app.json.dumps({'event': event, 'Metadata': {'type': kind, 'ratingKey': '5'}}).encode()
                   + b'\r\n--x\r\nContent-Disposition: form-data; name="thumb"; filename="t.jpg"\r\n\r\n\xff\xd8\x00\r\n--x--\r\n')
            self.assertEqual(app.players.read('/plex', 'multipart/form-data; boundary=x', raw), (event, path))

    def test_plugin(self):
        self.assertEqual(app.players.read('/play', 'application/json', b'{"file": "/data/tv/a.mkv", "event": "play"}'),
                         ('play', '/data/tv/a.mkv'))

    def test_names(self):
        self.assertEqual(app.subs.short_name('/a/F.chi.srt'), '/a/F.zh.srt')
        for n in ('/a/F.hin.srt', '/a/F.en.srt', '/a/F.srt'):
            self.assertIsNone(app.subs.short_name(n))


class Requests(English):
    def setUp(self):
        super().setUp()
        was = {k: getattr(app, k) for k in ('ON_REQUEST', 'ALWAYS', 'WANTED', 'REST', 'translate', 'probe', 'model_can', 'FAST_MODELS')}
        self.addCleanup(lambda: [setattr(app, k, v) for k, v in was.items()])
        app.ON_REQUEST = ['de', 'fr', 'sv']
        app.model_can, app.FAST_MODELS = app.SOURCES, self.dir.name  # No fast one

    def test_what_can_be_made(self):
        self.assertEqual([app.route(x) for x in ('zh', 'pt', 'de', 'sv')], ['model', 'model', 'model', None])
        app.probe = lambda v: [track('audio', 'eng', 1), track('audio', 'fre', 2)]
        self.sub('fr', 'Bonjour')
        self.assertEqual(app.sort_requested(self.video, ['ger', 'DE', 'zh', 'fr', 'es', 'sv']), (['de'], ['es', 'sv']))
        app.probe = lambda v: [track('audio', 'swe', 1)]
        self.assertEqual(app.sort_requested(self.video, ['sv']), (['sv'], []))  # From its sound track

    def test_requested_comes_after_the_usual_ones(self):
        app.translate = lambda t, language: f'{language}: {t}'
        self.sub('en', 'What are you doing?', 'I do not know.', 'Come here now.')
        app.request(self.db, self.video, True, ['de'])
        app.request(self.db, self.video, True)  # Without a language, which doesn't undo it
        self.assertEqual(self.kinds(), {'hear', 'ask:de'})
        self.assertFalse(app.model_step(self.db))
        self.db.execute("delete from jobs where kind='hear'")
        self.assertTrue(app.model_step(self.db))
        with open(f'{self.dir.name}/Film (2000).de.srt', encoding='utf-8') as f:
            self.assertIn('German: What are you doing?', f.read())
        self.assertEqual(self.kinds(), {'refresh'})
        self.assertFalse(os.path.exists(f'{self.dir.name}/Film (2000).fr.srt'))

    def test_untranslated_result_is_not_kept(self):
        self.sub('en', *['What are you doing?', 'I do not know him.', 'Come over here now.'])
        app.translate = lambda t, language: t
        self.assertEqual(app.model_video(self.db, self.video, 'de'), 'the translation is mostly still English')

    def test_requested_sound_track_is_transcribed(self):
        self.sub('en', 'You and I.')
        app.probe = lambda v: [track('audio', 'eng', 1), track('audio', 'ger', 2)]
        self.assertEqual(app.to_hear(self.db, self.video), [])
        app.add(self.db, self.video, 'ask:de', app.NEW)
        self.assertEqual(app.to_hear(self.db, self.video), [(2, 'de', False)])

    def test_others_that_are_always_made(self):
        app.ALWAYS, app.REST = ['en', 'pt', 'sv'], ['pt', 'sv']  # No Chinese
        app.WANTED = set(app.ALWAYS)
        self.sub('en', 'You and I.')
        app.queue_after(self.db, self.video, app.NEW)
        self.assertEqual(self.kinds(), {'ask:pt', 'merge'})  # Nothing knows Swedish
        self.db.execute('delete from jobs')
        app.model_can = None  # Ollama isn't up yet, so it waits
        app.queue_after(self.db, self.video, app.NEW)
        self.assertEqual(self.kinds(), {'ask:pt', 'merge'})

    def test_waits_for_ollama(self):
        self.sub('en', 'What are you doing?', 'I do not know.', 'Come here now.')
        app.add(self.db, self.video, 'ask:de', app.NEW)
        for app.model_can in (None, set()):
            self.assertFalse(app.ask_step(self.db) or app.english_step(self.db))

        def gone(t, language):
            raise app.Away('Ollama: gone')
        app.model_can, app.translate = app.SOURCES, gone
        self.addCleanup(app.notice.clear)
        with self.assertLogs(level='WARNING'):
            self.assertFalse(app.ask_step(self.db))
        kind, tries, after = self.db.execute('select kind, tries, after from jobs').fetchone()
        self.assertEqual((kind, tries), ('ask:de', 0))  # It doesn't count against the video
        self.assertGreater(after, app.time.time())
        self.assertIn('Waiting for Ollama', app.notice['ollama'])

    def test_only_english_and_chinese(self):
        app.ALWAYS, app.WANTED, app.REST, app.ON_REQUEST = ['en', 'zh'], {'en', 'zh'}, [], ['pt', 'it']
        self.sub('en', 'What are you doing?', 'I do not know.', 'Come here now.')
        app.queue_after(self.db, self.video, app.NEW)
        self.assertEqual(self.kinds(), {'zh', 'merge'})
        self.assertEqual(app.sort_requested(self.video, ['por', 'it', 'zh']), (['pt', 'it'], []))
        app.translate = lambda t, language: f'{language}: {t}'
        self.assertIsNone(app.model_video(self.db, self.video, 'pt'))
        self.assertTrue(os.path.exists(f'{self.dir.name}/Film (2000).pt.srt'))

    def test_offers(self):
        self.assertEqual(app.offers(), {'always': ['en', 'zh', 'pt', 'it'], 'merged': ['en+zh'], 'on_request': ['de', 'fr'], 'only_from_sound': ['sv'], 'merge_on_request': True})
        app.ALWAYS = ['en']
        self.assertEqual(app.offers()['merged'], [])

    def test_pairs_are_sorted_out(self):
        self.sub('fr', 'Bonjour')
        self.sub('de-en.de+en', 'x')
        app.probe = lambda v: [track('audio', 'eng', 1)]
        self.assertEqual(app.sort_pairs(self.video, ['fr+en', 'EN+FRE', 'en+zh', 'de+en', 'en+de', 'fr+fr', 'en+sv', 'en+ja', 'fr', 'zh+en']),
                         (['fr+en', 'en+fr', 'en+de', 'zh+en'], ['de'], ['fr+fr', 'en+sv', 'en+ja', 'fr']))

    def test_both_orders_are_made_after_their_languages(self):
        lines = ['What are you doing?', 'I do not know him.', 'Come over here now.', 'You and I are here.', 'That is the one.']
        self.sub('en', *lines)
        app.request(self.db, self.video, True, ['fr'], ['fr+en', 'en+fr'])
        self.assertFalse(app.merge_step(self.db))
        self.db.execute("delete from jobs where kind='hear'")
        self.assertFalse(app.merge_step(self.db))  # French isn't there yet
        app.translate = lambda t, language: f'{language}: {t}'
        app.model_step(self.db)
        self.assertTrue(app.merge_step(self.db) and app.merge_step(self.db))
        for name, first in (('fr-en.fr+en', ['French: ' + lines[0], lines[0]]), ('en-fr.en+fr', [lines[0], 'French: ' + lines[0]])):
            self.assertEqual(app.subs.cues(app.subs.read_text(f'{self.dir.name}/Film (2000).{name}.srt'))[0][2], first)
        self.assertEqual(self.kinds(), {'refresh'})
        self.assertEqual(app.sort_pairs(self.video, ['fr+en', 'en+fr']), ([], [], []))

    def test_pair_without_its_language_says_so(self):
        self.sub('en', *['You and I.'] * 6)
        app.add(self.db, self.video, 'merge:fr+en', app.NEW)
        self.assertTrue(app.merge_step(self.db))
        self.assertEqual(self.kinds(), set())
        self.assertIn('could not be made', self.db.execute('select note from actions order by id desc').fetchone()[0])

    def test_slow_pair_keeps_its_order(self):
        was, app.merge_video = app.merge_video, lambda db, v, slow, pair, new: app.SLOW
        self.addCleanup(setattr, app, 'merge_video', was)
        app.add(self.db, self.video, 'merge:fr+en', app.NEW)
        app.merge_step(self.db)
        self.assertEqual(self.kinds(), {'duo:fr+en'})

    def test_settings(self):
        os.environ['X_LANGS'] = ' ger, pt-br,sv ,,DE'
        self.addCleanup(os.environ.pop, 'X_LANGS')
        self.assertEqual(app.languages('X_LANGS', ''), ['de', 'pt', 'sv'])


class Inside(Requests):
    locals().update({n: None for n in dir(Requests) if n.startswith('test_')})  # Those have run already
    LINES = ['What are you doing?', 'I do not know him.', 'Come over here now.', 'You and I are here.', 'That is the one.', 'He was there with me.']

    def setUp(self):
        super().setUp()
        was = app.take_text, app.length
        self.addCleanup(lambda: (setattr(app, 'take_text', was[0]), setattr(app, 'length', was[1])))
        app.ALWAYS, app.WANTED, app.REST = ['en', 'zh'], {'en', 'zh'}, []
        app.idle.clear()
        self.texts = {2: self.LINES, 3: ['Que fais-tu ?', 'Je ne sais pas.', 'Viens ici.', 'Toi et moi.', "C'est lui.", 'Il est venu.']}
        app.take_text = lambda v, t: '\n'.join(
            ['Dialogue: 0,0:00:01.00,0:00:02.00,Signs,,0,0,0,,SHOP', r'Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,{\pos(1,2)}SIGN']
            + [f'Dialogue: 0,0:00:{i * 2:02}.50,0:00:{i * 2 + 1:02}.50,Default,,0,0,0,,{{\\i1}}{x}{{\\i0}}' for i, x in enumerate(self.texts[t])])
        app.length = lambda v: 60
        app.probe = lambda v: [track('audio', 'eng', 1), track('subtitle', 'eng', 2, codec='subrip'), track('subtitle', 'fre', 3, codec='ass')]

    def hidden(self):
        return sorted(n for n in os.listdir(self.dir.name) if n.startswith('.'))

    def test_copy_is_hidden_and_only_dialogue(self):
        got = app.copied(self.db, self.video, 'en')
        self.assertEqual([c[2] for c in app.subs.cues(app.subs.read_text(got.path))], [[x] for x in self.LINES])
        self.assertEqual(app.subs.cues(app.subs.read_text(got.path))[1][:2], (2500, 3500))
        self.assertEqual(app.subs.sidecars(self.video), [])
        self.assertEqual(app.copied(self.db, self.video, 'en').path, got.path)
        self.assertIsNone(app.copied(self.db, self.video, 'zh'))
        self.assertEqual(len(self.hidden()), 1)

    def test_wrong_ones_are_left_alone(self):
        self.texts[2] = self.texts[3]
        self.assertIsNone(app.copied(self.db, self.video, 'en'))
        self.assertEqual(app.wrong_text([(0, 1, ['這個說來對沒時會'])] * 6, 'zh'), 'it is Traditional Chinese')
        app.probe = lambda v: [track('subtitle', 'eng', 2, codec='hdmv_pgs_subtitle')]
        self.assertIsNone(app.copied(self.db, self.video, 'en'))

    def test_only_for_new_videos(self):
        self.assertEqual(app.source_for_chinese(self.video), 'nothing to translate from')
        self.assertEqual(self.hidden(), [])
        self.assertEqual(os.path.basename(app.source_for_chinese(self.video, self.db).path), self.hidden()[0])

    def test_pair_from_inside_then_cleaned(self):
        app.add(self.db, self.video, 'ask:fr', app.NEW)
        app.add(self.db, self.video, 'merge:fr+en', app.NEW)
        app.ask_step(self.db)  # Not translated, as French is inside
        app.clean_step(self.db), app.clean_step(self.db)
        self.assertEqual(len(self.hidden()), 1)  # Still needed
        app.merge_step(self.db)
        with open(f'{self.dir.name}/Film (2000).fr-en.fr+en.srt', encoding='utf-8') as f:
            self.assertIn('Que fais-tu ?\nWhat are you doing?', f.read())
        self.assertFalse(os.path.exists(f'{self.dir.name}/Film (2000).fr.srt'))
        self.assertEqual(len(self.hidden()), 2)
        app.clean_step(self.db)
        self.assertEqual(len(self.hidden()), 2)
        app.clean_step(self.db)
        self.assertEqual(self.hidden(), [])
        self.assertEqual(self.db.execute('select count(*) from copies').fetchone(), (0,))

    def test_changed_copy_is_kept(self):
        path = app.copied(self.db, self.video, 'en').path
        with open(path, 'a') as f:
            f.write('mine')
        app.clean_step(self.db), app.clean_step(self.db)
        self.assertTrue(os.path.exists(path))
        self.assertEqual(self.db.execute("select count(*) from actions where action='kept'").fetchone(), (1,))

    def test_foreign_sound_is_not_transcribed_with_english_inside(self):
        app.probe = lambda v: [track('audio', 'jpn', 1), track('subtitle', 'eng', 2, codec='subrip')]
        self.assertEqual(app.to_hear(self.db, self.video), [(1, 'ja', True)])
        self.assertEqual(app.to_hear(self.db, self.video, True), [])


class Queue(English):
    def hear(self, streams, answer=('zh', [(0, 900, ['我不知道'])]), **kw):
        """Run one hearing with a made-up file and a made-up subgen. Returns what subgen was asked."""
        asked = []

        def subgen(sound, lang):
            asked.append(lang)
            if isinstance(answer, Exception):
                raise answer
            return answer
        fake = {'probe': lambda v: streams, 'ask_subgen': subgen, 'BACKLOG': True, 'length': lambda v: 1000,
                'subprocess': type('P', (), {'run': staticmethod(lambda *a, **k: type('R', (), {'returncode': 0}))})}
        was = {k: getattr(app, k) for k in fake}
        for k, v in fake.items():
            setattr(app, k, v)
        try:
            return_value = app.hear_step(self.db, **kw)
            self.assertIn(return_value, (True, False))
        finally:
            for k, v in was.items():
                setattr(app, k, v)
        return asked

    def names(self):
        return sorted(n[11:] for n in os.listdir(self.dir.name) if n.endswith('.srt'))

    def test_heard_once_and_keeps_its_place(self):
        app.add(self.db, self.video, 'hear', app.FIRST, 7)
        self.assertEqual(self.hear([track('audio', 'chi')]), ['zh'])
        self.assertEqual(self.names(), ['.zh.srt'])
        self.assertEqual(self.db.execute('select kind, prio, added from jobs').fetchall(), [('en', app.FIRST, 7)])
        app.request(self.db, self.video, True)
        app.request(self.db, self.video, True)
        self.assertEqual(self.db.execute("select count(*) from jobs where kind='hear'").fetchone(), (1,))
        self.assertEqual(self.hear([track('audio', 'chi')]), [])  # It is there now
        self.assertFalse([n for n in os.listdir(self.dir.name) if n.endswith('.tmp')])

    def test_old_names_count_and_are_renamed(self):
        self.sub('chi', '我不知道')
        app.request(self.db, self.video)
        self.assertEqual(self.hear([track('audio', 'zho')]), [])
        self.assertEqual(self.names(), ['.zh.srt'])

    def test_a_second_chinese_is_left_alone(self):
        self.sub('chi', '我不知道')
        self.sub('zh-hans', '你好吗')
        app.tidy(self.db, self.video)
        self.assertEqual(self.names(), ['.chi.srt', '.zh-hans.srt'])

    def test_subtitles_inside_count_unless_forced(self):
        app.request(self.db, self.video)
        self.assertEqual(self.hear([track('audio', 'eng'), track('subtitle', 'eng')]), [])
        app.request(self.db, self.video)
        self.assertEqual(self.hear([track('audio', 'eng'), track('subtitle', 'eng', forced=1)], ('en', [(0, 9, ['You.'])])), ['en'])

    def test_signs_only_is_not_a_subtitle(self):
        def ass(*texts, style='Default'):
            return ''.join(f'Dialogue: 0,0:00:{i:02}.00,0:00:{i:02}.90,{style},,0,0,0,,{t}\n' for i, t in enumerate(texts))
        self.assertEqual(app.spoken_lines(ass('Hello, you.', '{\\i1}Yes{\\i0}', '{\\pos(10,20)}SHOP', '{\\k20}la', '{\\an8}Up here')), 3)
        self.assertEqual(app.spoken_lines(ass('Lantern', style='Signs_Top')), 0)
        sound = track('audio', 'eng', 1)
        for title, full in (('Signs & Songs', False), ('Full Subtitles', True), ('Full + Signs', True), ('', True)):
            self.assertEqual(app.is_inside(self.db, self.video, [sound, track('subtitle', 'eng', 2, title)], 'en'), full, title)
        for key, full in ((2, False), (12, True)):  # Lines a minute, already counted
            self.db.execute('insert or replace into meta values(?,?)', (f'inside 2 {os.stat(self.video).st_mtime} {self.video}', str(key)))
            self.assertEqual(app.is_inside(self.db, self.video, [track('subtitle', 'eng', 2, codec='ass')], 'en'), full)

    def test_main_sound_first_and_one_for_each_language(self):
        self.assertEqual(app.sounds([track('audio', 'eng', 1, default=1, comment=1), track('audio', 'jpn', 2)]), [(2, 'ja')])
        self.assertEqual(app.sounds([track('audio', 'eng', 1), track('audio', 'chi', 2, default=1), track('audio', 'eng', 3)]), [(2, 'zh'), (1, 'en')])
        self.assertEqual(app.sounds([track('audio', 'und', 1), track('audio', 'und', 2)]), [(1, ''), (2, '')])
        self.assertEqual(app.sounds([track('audio', 'eng', 1, comment=1)]), [(1, 'en')])  # All there is
        self.assertEqual(app.sounds([track('video', 'eng')]), [])

    def test_every_language_before_translating(self):
        two = [track('audio', 'chi', 1, default=1), track('audio', 'eng', 2)]
        app.request(self.db, self.video)
        self.assertEqual(self.hear(two, kinds=('hear',)), ['zh'])
        self.assertEqual(self.kinds(), {'also', 'refresh'})  # No English is translated while its own sound is waiting
        self.assertEqual(self.hear(two, kinds=('hear',)), [])  # Only the other lane does those
        self.assertEqual(self.hear(two, ('en', [(0, 9, ['You.'])])), ['en'])
        self.assertEqual(self.names(), ['.en.srt', '.zh.srt'])
        self.assertEqual(self.kinds(), {'zh', 'ask:pt', 'ask:it', 'merge', 'refresh'})
        self.assertEqual(self.asked, [])

    def test_only_the_dub_is_missing(self):
        self.sub('zh', '我不知道')
        app.request(self.db, self.video)
        two = [track('audio', 'chi', 1), track('audio', 'eng', 2)]
        self.assertEqual(self.hear(two), [])
        self.assertEqual(self.kinds(), {'also'})
        self.assertEqual(self.hear(two, ('en', [])), ['en'])  # Silent, so English is translated after all
        self.assertEqual(self.kinds(), {'en'})

    def test_new_videos_come_before_other_languages(self):
        app.add(self.db, 'dub', 'also', app.NEW, 1)
        app.add(self.db, self.video, 'hear', app.NEW, 5)
        self.assertEqual(self.hear([track('audio', 'jpn')]), ['ja'])

    def test_translating_waits_for_the_sound(self):
        self.sub('zh', '我不知道')
        app.add(self.db, self.video, 'en', app.OLD_ZH)
        app.add(self.db, self.video, 'also', app.OLD_ZH)
        self.assertFalse(app.english_step(self.db))

    def test_language_is_voted_on(self):
        said = iter([('en', [(0, 1, ['hm'])]), ('en', []), ('zh', [(0, 1, ['我不知道'])]), ('zh', [(0, 1, ['你好'])]), ('ko', [(0, 1, ['x'])])])
        was = app.take_sound, app.length, app.ask_subgen
        app.take_sound, app.length, app.ask_subgen = lambda *a: None, lambda v: 1000, lambda *a: next(said)
        try:
            self.assertEqual(app.spoken_language('v', 1, 'x'), 'zh')
        finally:
            app.take_sound, app.length, app.ask_subgen = was

    def test_unlabelled_sound_is_checked_first(self):
        app.request(self.db, self.video)
        self.assertEqual(self.hear([track('audio', 'und')]), ['', '', '', 'zh'])
        app.request(self.db, self.video)
        self.assertEqual(self.hear([track('audio', 'und')]), [])  # Remembered

    def test_giving_up_goes_on_with_the_rest(self):
        self.sub('zh', '我不知道')
        app.add(self.db, self.video, 'also', app.NEW)
        self.db.execute('update jobs set tries=3')
        with self.assertLogs(level='WARNING'):
            self.hear([track('audio', 'chi', 1), track('audio', 'eng', 2)], OSError('no'))
        self.assertEqual(self.kinds(), {'en'})

    def test_silent_film_is_not_heard_twice(self):
        for asked in (['ja'], []):
            app.request(self.db, self.video)
            self.assertEqual(self.hear([track('audio', 'jpn')], ('ja', [])), asked)
        self.assertEqual(self.names(), [])

    def test_failure_leaves_no_file_and_is_asked_again(self):
        app.request(self.db, self.video)
        with self.assertLogs(level='WARNING'):
            self.hear([track('audio', 'jpn')], RuntimeError('subgen failed'))
        self.assertEqual((self.names(), self.db.execute('select kind, tries from jobs').fetchall()), ([], [('hear', 1)]))
        self.assertEqual(app.hearing, set())

    def test_restart_of_subgen_costs_no_try(self):
        app.request(self.db, self.video)
        with self.assertLogs(level='WARNING'):
            self.hear([track('audio', 'jpn')], app.Away('restarting'))
        self.assertEqual((self.names(), self.db.execute('select kind, tries from jobs').fetchall()), ([], [('hear', 0)]))
        was, app.SUBGEN = app.SUBGEN, 'http://127.0.0.1:1'
        self.addCleanup(setattr, app, 'SUBGEN', was)
        self.assertRaises(app.Away, app.ask_subgen, __file__, '')
        self.assertFalse(app.subgen_lock.locked())

    def langs(self, *sound, inside=()):
        was, app.probe = app.probe, lambda v: ([track('audio', x, i) for i, x in enumerate(sound)]
                                               + [track('subtitle', x, 90) for x in inside])
        try:
            return [x[1] for x in app.to_hear(self.db, self.video)]
        finally:
            app.probe = was

    def test_only_wanted_languages(self):
        self.assertEqual(self.langs('jpn', 'eng', 'hin', 'tam', 'chi'), ['en', 'zh'])
        self.assertEqual(self.langs('jpn', 'hin'), ['ja'])  # Nothing else to make English from
        self.assertEqual(self.langs('jpn', 'hin', inside=['eng']), ['ja'])  # English inside can't be translated from
        self.assertEqual(self.langs('eng', 'jpn', inside=['eng']), [])
        self.sub('en', 'You and I.')
        self.assertEqual(self.langs('jpn', 'hin'), [])

    def test_busy_plex_is_asked_again(self):
        was = app.players.plex_file, app.usable
        self.addCleanup(lambda: (setattr(app.players, 'plex_file', was[0]), setattr(app, 'usable', was[1])))

        def busy(key):
            raise TimeoutError()
        app.players.plex_file, app.usable = busy, lambda v: True
        inner = app.json.dumps({'event': 'media.play', 'Metadata': {'type': 'movie', 'ratingKey': '5'}})
        with self.assertRaises(app.players.Busy) as e:
            app.players.read('/plex', 'application/json', app.json.dumps({'payload': inner}).encode())
        app.add(self.db, e.exception.key, 'find', app.NEW, 1)
        with self.assertLogs(level='WARNING'):
            app.find_step(self.db)
        self.assertEqual(self.kinds(), {'find'})
        self.db.execute('update jobs set after=0')
        app.players.plex_file = lambda key: self.video
        app.find_step(self.db)
        self.assertEqual(self.db.execute('select path, kind, added from jobs').fetchall(), [(self.video, 'hear', 1)])

    def test_new_lane_leaves_the_old_library(self):
        app.add(self.db, self.video, 'hear', app.OLD_HEAR)
        self.assertEqual(self.hear([track('audio', 'jpn')], kinds=('hear',)), [])
        app.hearing.add(self.video)
        app.request(self.db, self.video)
        try:
            self.assertEqual(self.hear([track('audio', 'jpn')]), [])  # The other lane has it
        finally:
            app.hearing.clear()

    def test_only_new_videos_are_refreshed(self):
        app.tell_players(self.db, self.video, app.OLD_MERGE)
        self.assertEqual(self.kinds(), set())
        app.tell_players(self.db, self.video, app.NEW)
        self.assertFalse(app.refresh_step(self.db))  # Waits for more changes first
        self.assertEqual(self.kinds(), {'refresh'})

    def test_really_sent_to_subgen(self):
        """The real upload code against a small server."""
        import http.server
        import threading
        seen = {}

        class Subgen(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                seen.update(path=self.path, body=self.rfile.read(int(self.headers['Content-Length'])), kind=self.headers['Content-Type'])
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"language": "ja", "segments": [{"start": 1.5, "end": 2, "text": "a\\nb"}, {"start": 3, "end": 4, "text": " "}]}')

            def log_message(self, *a):
                pass
        s = http.server.HTTPServer(('127.0.0.1', 0), Subgen)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        was, app.SUBGEN = app.SUBGEN, f'http://127.0.0.1:{s.server_port}'
        try:
            with open(f'{self.dir.name}/s.flac', 'wb') as f:
                f.write(b'fLaC\x00\xff' * 50000)
            self.assertEqual(app.ask_subgen(f'{self.dir.name}/s.flac', ''), ('ja', [(1500, 2000, ['a', 'b'])]))
            self.assertFalse(app.subgen_lock.locked())
        finally:
            app.SUBGEN = was
            s.shutdown()
            s.server_close()
        self.assertNotIn('language', seen['path'])
        self.assertIn(b'fLaC\x00\xff' * 50000 + b'\r\n--', seen['body'])

    def test_slow_merge_has_its_own_lane(self):
        was, app.merge_video = app.merge_video, lambda db, v, slow, pair, new: app.SLOW if not slow else None
        try:
            app.add(self.db, self.video, 'merge', app.NEW)
            app.merge_step(self.db)
            self.assertEqual(self.kinds(), {'duo'})
            app.duo_step(self.db)
            self.assertEqual(self.kinds(), {'refresh'})
        finally:
            app.merge_video = was

    def test_old_library_waits_when_off(self):
        app.add(self.db, self.video, 'merge', app.OLD_MERGE)
        self.assertFalse(app.merge_step(self.db))


if __name__ == '__main__':
    unittest.main()
