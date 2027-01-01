import io
import json
import os
import tempfile
import unittest
from unittest import mock

import common  # noqa: F401 first, as it sets the settings
import app
import players
import settings


class Values(unittest.TestCase):
    def env(self, **new):
        p = mock.patch.dict(os.environ, new)
        p.start()
        self.addCleanup(p.stop)

    def file(self, text):
        with tempfile.NamedTemporaryFile('w', delete=False, encoding='utf-8') as f:
            f.write(text)
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_value_or_file(self):
        self.assertEqual(settings.get('A_TOKEN', 'none'), 'none')
        self.env(A_TOKEN=' abc ', B_TOKEN='', B_TOKEN_FILE=self.file('from a file\n'))  # Compose sets the unused ones to nothing
        self.assertEqual(settings.get('A_TOKEN'), 'abc')
        self.assertEqual(settings.get('B_TOKEN'), 'from a file')

    def test_not_both_and_has_to_exist(self):
        self.env(A_TOKEN='abc', A_TOKEN_FILE=self.file('x'), B_TOKEN_FILE='/not/there')
        for name in ('A_TOKEN', 'B_TOKEN'):
            with self.assertRaises(settings.Wrong) as e:
                settings.get(name)
            self.assertIn(f'{name}_FILE', str(e.exception))
            self.assertNotIn('abc', str(e.exception))

    def test_kinds(self):
        self.env(A='yes', B='0', C='maybe', D='3', E='0', F='x', G='/a, /b/', H='a', I='ollama:11434', J='http://o:1/')
        self.assertEqual((settings.yes('A'), settings.yes('B'), settings.yes('Z', True)), (True, False, True))
        self.assertEqual(settings.number('D', 2, 1, int), 3)
        self.assertEqual(settings.folders('G', '/data/tv'), ('/a', '/b'))
        self.assertEqual(settings.url('J'), 'http://o:1')
        for wrong in (lambda: settings.yes('C'), lambda: settings.number('E', 2, 1, int), lambda: settings.number('F', 2),
                      lambda: settings.folders('H', '/data/tv'), lambda: settings.url('I')):
            self.assertRaises(settings.Wrong, wrong)

    def test_paths(self):
        self.env(PATH_MAP='/mnt/films=/data/movies, /mnt=/data/other', EMBY_PATH_MAP='\\\\nas\\tv=/data/tv,D:\\Films=/data/movies')
        self.assertEqual(settings.ours('/mnt/films/A/a.mkv', 'plex'), '/data/movies/A/a.mkv')
        self.assertEqual(settings.ours('/mnt/films2/a.mkv'), '/data/other/films2/a.mkv')
        self.assertEqual(settings.ours('/data/movies/a.mkv'), '/data/movies/a.mkv')
        self.assertEqual(settings.ours('\\\\nas\\tv\\Show\\a.mkv', 'emby'), '/data/tv/Show/a.mkv')
        self.assertEqual(settings.ours('D:\\Films\\a.mkv', 'emby'), '/data/movies/a.mkv')
        self.assertEqual(settings.theirs('/data/tv/Show/a.mkv', 'emby'), '\\\\nas\\tv\\Show\\a.mkv')
        self.assertEqual(settings.theirs('/data/movies/A/a.mkv', 'plex'), '/mnt/films/A/a.mkv')
        self.env(PATH_MAP='/mnt/films')
        self.assertRaises(settings.Wrong, settings.path_map)

    def test_message_from_the_plugin(self):
        self.env(EMBY_PATH_MAP='/mnt/films=/data/movies')
        raw = json.dumps({'file': '/mnt/films/A/a.mkv', 'event': 'play', 'source': 'emby'}).encode()
        self.assertEqual(players.read('/play', 'application/json', raw), ('play', '/data/movies/A/a.mkv'))

    def test_players_are_optional_and_apart(self):
        seen = []

        def ask(url, h, body=None):
            seen.append(url)
            if 'plex' in url:
                raise OSError('away')
            return {'Items': []}
        with mock.patch.multiple(players, PLEX='', EMBY='', JELLYFIN='', ask=ask):
            players.refresh('/data/movies/a.mkv')
            self.assertEqual(seen, [])
            players.check()
        with mock.patch.multiple(players, PLEX='http://plex', EMBY='http://emby', JELLYFIN='http://jellyfin', ask=ask):
            with self.assertRaises(OSError) as e:
                players.refresh('/data/movies/a.mkv')
            self.assertEqual(str(e.exception), 'Plex: away')
            self.assertEqual(len([x for x in seen if 'emby/Library' in x or 'jellyfin/Library' in x]), 2)

    def test_without_a_key_it_carries_on(self):
        self.addCleanup(app.notice.clear)
        self.env(EMBY_TOKEN='abc', SONARR_API_KEY='abc')
        with mock.patch.multiple(players, PLEX='http://plex', EMBY='http://emby', JELLYFIN=''), \
                mock.patch.dict(app.ARRS, radarr='http://radarr', sonarr='http://sonarr'):
            with self.assertLogs(level='WARNING'):
                app.check_settings()
            self.assertEqual((players.in_use(), app.ARRS), (['Emby'], {'radarr': '', 'sonarr': 'http://sonarr'}))
        self.assertEqual(set(app.notice), {'Plex', 'Radarr'})
        self.assertIn('PLEX_TOKEN_FILE', app.notice['Plex'])


class Model(unittest.TestCase):
    def setUp(self):
        self.models, self.pulled, self.lines = [], [], [{'status': 'x', 'total': 100, 'completed': 50}, {'status': 'success'}]
        for p in (mock.patch.object(app.urllib.request, 'urlopen', self.opened), mock.patch.object(app.time, 'sleep'),
                  mock.patch.multiple(app, model_can=None, checked=0, OLLAMA='http://ollama', OLLAMA_PULL=True), mock.patch.dict(app.notice, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def opened(self, r, timeout=0):
        if isinstance(r, str):
            return io.BytesIO(json.dumps({'models': [{'name': x} for x in self.models]}).encode())
        self.pulled.append(json.loads(r.data)['model'])
        if 'error' not in self.lines[-1]:
            self.models = [app.MODEL]
        return io.BytesIO(b''.join(json.dumps(x).encode() + b'\n' for x in self.lines))

    def test_downloads_what_is_missing(self):
        app.pull_step(None)
        self.assertEqual(self.pulled, [])  # Not before Ollama has answered
        app.check_languages()
        self.assertEqual(app.model_can, set())
        with self.assertLogs(level='INFO'):
            app.pull_step(None)
        self.assertEqual((self.pulled, app.model_can, app.notice.get('ollama')), ([app.MODEL], app.SOURCES, ''))

    def test_says_so_when_it_may_not(self):
        app.OLLAMA_PULL = False
        with self.assertLogs(level='WARNING'):
            app.check_languages()
        app.pull_step(None)
        self.assertEqual(self.pulled, [])
        self.assertIn(f'ollama pull {app.MODEL}', app.notice['ollama'])

    def test_says_so_when_it_fails(self):
        self.lines = [{'error': 'no space left on device'}]
        app.check_languages()
        with self.assertLogs(level='WARNING'):
            app.pull_step(None)
        self.assertIn('no space left', app.notice['ollama'])
        self.assertEqual(app.model_can, set())
        app.check_languages()
        self.assertIn('no space left', app.notice['ollama'])  # Still there until it works


class Library(unittest.TestCase):
    def test_finds_what_is_missing(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
            root = root.replace('\\', '/')

            def film(name, *tags):
                os.makedirs(f'{root}/{name}')
                for end in ('.mkv', *(f'.{t}.srt' for t in tags)):
                    with open(f'{root}/{name}/{name}{end}', 'w', encoding='utf-8') as f:
                        f.write(app.subs.to_srt([(i * 2000, i * 2000 + 900, ['你是谁' if '.zh' in end else 'Was machst du']) for i in range(6)]))
            film('English', 'en'), film('Both', 'en', 'zh'), film('German', 'de'), film('None'), film('Gave up', 'en')
            with mock.patch.multiple(app, STATE=f'{root}/state.db', MOVIES=(root,), TV=(), BACKLOG=True, BACKLOG_TRANSCRIBE=False, REST=[]):
                db = app.connect()
                self.addCleanup(db.close)
                app.record(db, 'skipped', os.path.join(root, 'Gave up') + '/Gave up.mkv', note='zh: mostly still English')
                db.execute('update actions set at=at+60')
                with self.assertLogs(level='INFO'):
                    app.library_step(db)

                def jobs():
                    return {(os.path.basename(p)[:-4], k, n) for p, k, n in db.execute('select path, kind, prio from jobs')}
                first = {('English', 'zh', app.OLD_ZH), ('Both', 'merge', app.OLD_MERGE), ('German', 'en', app.OLD_ZH)}
                self.assertEqual(jobs(), first)
                app.BACKLOG_TRANSCRIBE = True
                app.library_step(db)
                self.assertEqual(jobs(), first)  # Not again yet
                db.execute("delete from meta where key='library'")
                app.library_step(db)
                self.assertEqual(jobs(), first | {('None', 'hear', app.OLD_HEAR)})
