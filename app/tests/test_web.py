import http.client
import json
import os
import tempfile
import threading
import time
import unittest

os.environ['LANGUAGES_ALWAYS'] = 'en,zh,pt,it'  # The same as test_app.py, as they share one app

import common  # noqa: F401 first, as it sets the settings
import app
import web


class Page(unittest.TestCase):
    """Through the real server, with a film and a show in temporary folders."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = self.dir.name.replace('\\', '/')
        was = (app.STATE, app.MOVIES, app.TV, app.usable, app.probe, app.ON_REQUEST, app.model_can, app.ALWAYS, app.WANTED, web.title)

        def back():
            (app.STATE, app.MOVIES, app.TV, app.usable, app.probe, app.ON_REQUEST, app.model_can, app.ALWAYS, app.WANTED, web.title) = was
        self.addCleanup(self.dir.cleanup)
        self.addCleanup(back)
        app.STATE = f'{root}/state.db'
        app.ALWAYS, app.WANTED, app.ON_REQUEST = ['en', 'zh'], {'en', 'zh'}, ['fr', 'es']
        app.model_can = {'zh', 'fr', 'es'}
        app.MOVIES, app.TV = (f'{root}/movies',), (f'{root}/tv',)
        app.probe = lambda v: [{'index': 0, 'codec_type': 'audio', 'tags': {'language': 'eng'}}]
        self.film = f'{root}/movies/A Film (2000) {{tmdb-1}}/A Film (2000) {{tmdb-1}}.mkv'
        self.episode = f'{root}/tv/The Show (2001) {{tvdb-2}}/Season 1/s01e01 Start.mkv'
        for p in (self.film, self.episode):
            os.makedirs(os.path.dirname(p))
            open(p, 'w').close()
        open(self.film[:-4] + '.en.srt', 'w').close()
        self.db = app.connect()
        self.addCleanup(self.db.close)
        web.kept.clear()
        app.doing.clear()
        self.server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, path, body=None, **headers):
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        self.addCleanup(c.close)
        c.request('GET' if body is None else 'POST', path, None if body is None else json.dumps(body),
                  {k.replace('_', '-'): v for k, v in headers.items()})
        r = c.getresponse()
        data = r.read()
        return r.status, json.loads(data) if r.headers['Content-Type'] == 'application/json' else data.decode()

    def press(self, **body):
        return self.ask('/api/do', body, X_MultiSub='page')

    def jobs(self, path=None):
        return {k: p for k, p in self.db.execute('select kind, prio from jobs where path=?', (path or self.film,))}

    def find(self, where, **q):
        return self.ask(where + '?' + app.urllib.parse.urlencode(q))

    def test_problems_are_shown(self):
        self.addCleanup(app.notice.clear)
        app.notice.update(ollama='Ollama does not have the model.', subgen='')
        self.assertEqual(self.ask('/api/overview')[1]['notices'], ['Ollama does not have the model.'])

    def test_page_only_for_browsers(self):
        code, body = self.ask('/', Accept='text/html,*/*')
        self.assertEqual((code, '<title>MultiSub</title>' in body), (200, True))
        self.assertEqual(set(self.ask('/')[1]), {'jobs', 'done'})

    def test_status_counts(self):
        now = time.time()
        app.add(self.db, self.film, 'zh', app.NEW)
        app.add(self.db, self.film, 'refresh', app.NEW)  # Not a subtitle
        for n in range(20):
            app.add(self.db, f'/old{n}', 'zh', app.OLD_ZH)
        for n in range(11):  # Ten in a day, so 20 more take about two days
            self.db.execute("insert into actions(at, action, path, note) values(?, 'translated', '/x', 'fast, 9 cues in 1s')", (now - n * 8640,))
        app.record(self.db, 'skipped', self.film, note='zh: no')
        got = self.ask('/status')[1]
        self.assertEqual((got['new'], got['library'], got['problems_today'], got['working']), (1, 20, 1, 0))
        self.assertIn(got['today'], (10, 11))
        self.assertAlmostEqual(got['days_left'], 1.8, delta=0.1)

    def test_days_left_needs_something_to_go_by(self):
        app.add(self.db, '/old', 'zh', app.OLD_ZH)
        self.assertIsNone(self.ask('/status')[1]['days_left'])

    def test_every_lane_shows_its_work(self):
        app.doing[1] = ('ask:fr', self.film, time.time() - 5)
        app.doing[2] = ('zh', self.film, time.time())
        got = self.ask('/api/overview')[1]
        self.assertEqual([x['what'] for x in got['now']], ['Translate to French', 'Translate to Chinese'])
        self.assertEqual(got['now'][0]['title'], 'A Film (2000)')
        self.assertEqual(got['status']['working'], 2)

    def test_steps_say_what_they_do(self):
        app.add(self.db, self.film, 'ask:fr', app.NEW)
        was, seen = app.model_video, []
        self.addCleanup(setattr, app, 'model_video', was)
        app.model_video = lambda *a: seen.append(list(app.doing.values())[0][:2])
        app.ask_step(self.db)
        self.assertEqual(seen, [('ask:fr', self.film)])

    def test_search_and_folder(self):
        self.assertEqual([x['title'] for x in self.find('/api/search', q='film 2000')[1]], ['A Film (2000)'])
        self.assertTrue(self.find('/api/search', q='SHOW')[1][0]['show'])
        self.assertEqual(self.find('/api/search', q=' ')[1], [])
        folder = self.find('/api/search', q='show')[1][0]['folder']
        got = self.find('/api/folder', path=folder)[1]
        self.assertEqual([(x['name'], x['group'], x['missing']) for x in got], [('s01e01 Start', 'Season 1', ['en', 'zh', 'en+zh'])])

    def test_details(self):
        open(self.film[:-4] + '.fr-en.fr+en.srt', 'w').close()
        app.record(self.db, 'merged', self.film, self.film[:-4] + '.fr-en.fr+en.srt', note='same timing')
        code, got = self.find('/api/video', path=self.film)
        self.assertEqual((code, got['title'], got['missing'], got['sound']), (200, 'A Film (2000)', ['zh', 'en+zh'], ['English']))
        self.assertEqual([x['tag'] for x in got['files']], ['en', 'fr+en'])
        self.assertEqual(got['recent'][0]['what'], 'Merged French + English')
        self.assertEqual(got['can_ask'], ['fr', 'es'])

    def test_from_the_record_to_the_video(self):
        app.record(self.db, 'translated', self.film[:-4] + '.en.srt', self.film[:-4] + '.zh.srt')
        found = self.find('/api/recent')[1][0]['find']
        self.assertEqual(self.find('/api/video', path=found)[1]['path'], self.film)

    def test_nothing_outside_the_library(self):
        for p in ('/etc/passwd', f'{app.MOVIES[0]}/../state.db', f'{app.MOVIES[0]}/../../x.mkv', ''):
            self.assertEqual(self.find('/api/video', path=p)[0], 404)
            self.assertEqual(self.find('/api/folder', path=p)[0], 404)
            self.assertEqual(self.press(action='front', path=p)[0], 400)

    def test_request(self):
        code, got = self.press(action='request', path=self.film, languages=['fr'], merged=['fr+en'])
        self.assertEqual((code, got['message']), (200, 'Queued: French, French + English.'))
        self.assertEqual(self.jobs(), {'hear': 0, 'ask:fr': 0, 'merge:fr+en': 0})

    def test_request_what_is_missing(self):
        self.assertIn('what it is missing', self.press(action='request', path=self.film, languages=['zh'], merged=['en+zh'])[1]['message'])
        self.assertEqual(self.jobs(), {'hear': 0})

    def test_request_that_cannot_or_need_not_be(self):
        self.assertIn("can't be made", self.press(action='request', path=self.film, languages=['de'])[1]['message'])
        open(self.film[:-4] + '.fr.srt', 'w').close()
        self.assertEqual(self.press(action='request', path=self.film, languages=['fr'])[1]['message'], 'It has that already.')
        self.assertEqual(self.jobs(), {})

    def test_front(self):
        app.add(self.db, self.film, 'zh', app.OLD_ZH)
        self.db.execute('update jobs set tries=2, after=9e9')
        self.press(action='front', path=self.film)
        self.assertEqual(self.db.execute('select prio, added, after from jobs').fetchone(), (0, 1, 0))

    def test_cancel_leaves_what_runs(self):
        for k in ('hear', 'ask:fr', 'merge:fr+en'):
            app.add(self.db, self.film, k, app.NEW)
        app.add(self.db, self.episode, 'hear', app.NEW)
        app.doing[1] = ('hear', self.film, time.time())
        self.assertIn('has to finish', self.press(action='cancel', path=self.film, kind='hear')[1]['message'])
        self.press(action='cancel', path=self.film, kind='ask:fr')
        self.assertEqual(set(self.jobs()), {'hear', 'merge:fr+en'})
        self.press(action='cancel', path=self.film)
        self.assertEqual(set(self.jobs()), {'hear'})
        self.assertEqual(set(self.jobs(self.episode)), {'hear'})
        self.assertEqual(self.press(action='cancel', path=self.film, kind="x' or 1=1")[0], 400)

    def test_retry_from_the_problems(self):
        app.record(self.db, 'skipped', self.film, note='ask:fr: no English to translate from')
        app.record(self.db, 'no speech', self.film, note='1')
        got = self.find('/api/recent', problems=1)[1]
        self.assertEqual([(x['what'], x['why'], x['kind']) for x in got],
                         [('no speech', 'no speech in it', None), ('Translate to French', 'no English to translate from', 'ask:fr')])
        self.press(action='retry', path=got[1]['path'], kind=got[1]['kind'])
        self.assertEqual(set(self.jobs()), {'hear', 'ask:fr'})

    def test_other_websites_cannot_press(self):
        body = {'action': 'cancel', 'path': self.film}
        self.assertEqual(self.ask('/api/do', body)[0], 403)
        self.assertEqual(self.ask('/api/do', body, X_MultiSub='page', Origin='https://example.com')[0], 403)
        self.assertEqual(self.ask('/play', {'file': self.film}, Origin='https://example.com')[0], 403)
        self.assertEqual(self.ask('/api/do', body, X_MultiSub='page', Origin=f'http://127.0.0.1:{self.server.server_port}')[0], 200)
        self.assertEqual(self.ask('/play', {'file': self.film})[0], 200)  # The plugin sends no Origin

    def test_nonsense_is_refused(self):
        for body in ({}, [], {'action': 'request'}, {'action': 'boom', 'path': self.film}, {'action': 'request', 'path': self.film, 'languages': [1]},
                     {'action': 'retry', 'path': self.film}, {'action': 'retry', 'path': self.film, 'kind': 5}):
            self.assertEqual(self.ask('/api/do', body, X_MultiSub='page')[0], 400, body)
        self.assertEqual(self.jobs(), {})

    def test_what_is_inside_is_not_listed_as_requested(self):
        app.probe = lambda v: [{'index': 2, 'codec_type': 'subtitle', 'codec_name': 'subrip', 'tags': {'language': 'fre'}}]
        got = self.ask('/play', {'file': self.film, 'languages': ['fr', 'es'], 'merged': ['fr+en']})[1]
        self.assertEqual(got['requested'], ['es', 'fr+en'])
        self.assertIn('ask:fr', self.jobs())  # The label may be wrong, so the job still looks

    def test_health(self):
        self.assertEqual(self.ask('/health'), (200, {'ok': True}))
        t = threading.Thread(target=int, name='hear_step')
        t.start()
        t.join()
        app.lanes.append(t)
        self.addCleanup(app.lanes.remove, t)
        self.assertEqual(self.ask('/health'), (503, {'stopped': ['hear_step']}))

    def test_names(self):
        app.MOVIES, app.TV = ('/data/movies',), ('/data/shows', '/data/tv')
        self.assertEqual(web.title('/data/tv/The Show (2001) {tvdb-2}/Season 1/s01e01 Start.mkv'), 'The Show (2001): s01e01 Start')
        self.assertEqual(web.title('/data/tv/The Show (2001) {tvdb-2}/Season 1/s01e01 Mr. Start.zh-hans.sdh.srt'), 'The Show (2001): s01e01 Mr. Start')
        self.assertEqual(web.video_of('/data/movies/F (2000)/F (2000).fr-en.fr+en.srt'), '/data/movies/F (2000)/F (2000)')


if __name__ == '__main__':
    unittest.main()
