"""What the page and Homepage show, and what the page's buttons do. There is no login here: that is for what is in front of it."""
import os
import posixpath
import re
import threading
import time

import subs

app = None  # app.py puts itself here

HEADERS = {'Cache_Control': 'no-store', 'X_Content_Type_Options': 'nosniff', 'Referrer_Policy': 'no-referrer',
           'Content_Security_Policy': "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                                      "connect-src 'self'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"}
DAY = 86400
MADE = ('transcribed', 'translated', 'merged', 'split')
PROBLEMS = ('skipped', 'no speech', 'kept')
HELPERS = ('refresh', 'find')  # Messages to the players, not subtitles
# Each of these works through its own part of the queue at its own speed: jobs, and what shows that one was done
LANES = (("kind='zh'", "action='translated' and note like 'fast,%'"),
         ("(kind='en' or kind like 'ask:%')", "action='translated' and note is not null and note not like 'fast,%'"),
         ("kind in ('hear', 'also')", "action='transcribed'"),
         ("kind like 'duo%'", "action='merged' and note like 'DuoSubs%'"))
KIND = re.compile(r'(hear|also|en|zh|merge|duo|find|refresh|ask:[a-z-]+|(merge|duo):[a-z]+\+[a-z]+)')


def page():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'page.html'), 'rb') as f:
        return f.read()


# --- Names -----------------------------------------------------------------

def language(code):
    return {'en': 'English', 'zh-hant': 'Traditional Chinese', 'sv': 'Swedish', 'da': 'Danish', 'no': 'Norwegian', 'fi': 'Finnish',
            'el': 'Greek', 'hu': 'Hungarian', 'ro': 'Romanian'}.get(code) or app.MODEL_KNOWS.get(code) or code


def pair(code):
    return ' + '.join(map(language, re.split(r'[+-]', code)))


def job_name(kind):
    what, _, which = kind.partition(':')
    if what == 'ask':
        return f'Translate to {language(which)}'
    usual = ', '.join(pair('+'.join(p)) for p in app.MERGED)
    return {'hear': 'Transcribe', 'also': 'Transcribe other languages', 'en': 'Translate to English', 'zh': 'Translate to Chinese',
            'merge': f'Merge {pair(which) if which else usual}',
            'duo': f'Match and merge {pair(which) if which else usual}', 'refresh': 'Tell Plex and Emby', 'find': 'Ask Plex which video'}.get(what, kind)


def roots():
    return app.MOVIES + app.TV


def title(path):
    """'Film (2000)' or 'Show: s01e02 Name' from a path. Radarr and Sonarr name the folders."""
    def clean(x):
        return re.sub(r'\s*\{(tmdb|tvdb|imdb|edition)-[^}]*\}', '', x)
    root = next((r for r in roots() if path.startswith(f'{r}/')), '')
    parts = path[len(root) + 1:].split('/')
    if not root or len(parts) < 2:
        return os.path.basename(path)
    return f'{clean(parts[0])}: {os.path.basename(video_of(path))}' if root in app.TV else clean(parts[0])


def video_of(path):
    """A subtitle or video without its extensions, to tell which video something in the record was about."""
    folder, name = os.path.split(path)
    while os.path.splitext(name)[1].lower() in subs.VIDEO_EXT | {'.srt'} or (
            subs.language(name.rpartition('.')[2].split('+')[0]) or name.rpartition('.')[2].lower() in subs.FLAGS) and '.' in name:
        name = name.rpartition('.')[0]
    return f'{folder}/{name}'


# --- Numbers ---------------------------------------------------------------

lock, kept = threading.Lock(), {}


def cached(key, seconds, make):
    """One at a time, so several open pages cost no more than one."""
    with lock:
        at, value = kept.get(key, (0, None))
        if time.time() - at >= seconds:
            value = make()
            kept[key] = time.time(), value
        return value


def days_left(db):
    """The slowest part of the queue decides. None until there are six hours, or 200 videos, to go by."""
    now, worst = time.time(), 0
    for waiting, done in LANES:
        left = db.execute(f'select count(*) from jobs where prio>? and {waiting}', (app.NEW,)).fetchone()[0]
        if not left:
            continue
        first, n = db.execute(f'select min(at), count(*) from actions where at>? and {done}', (now - 7 * DAY,)).fetchone()
        if not n or now - first < (DAY / 4 if n < 200 else 1800):
            return None
        worst = max(worst, left / n * (now - first) / DAY)
    return round(worst, 1) if worst < 10 else round(worst)


def status(db):
    def make():
        new, library = db.execute(f"""select coalesce(sum(prio<=?), 0), coalesce(sum(prio>?), 0) from jobs
            where kind not in {HELPERS}""", (app.NEW, app.NEW)).fetchone()
        since = time.time() - DAY
        made = dict(db.execute(f'select action, count(*) from actions where at>? and action in {MADE} group by 1', (since,)).fetchall())
        bad = db.execute(f'select count(*) from actions where at>? and action in {PROBLEMS}', (since,)).fetchone()[0]
        return {'new': new, 'library': library, 'today': sum(made.values()), 'days_left': days_left(db),
                'transcribed_today': made.get('transcribed', 0), 'translated_today': made.get('translated', 0),
                'merged_today': made.get('merged', 0), 'problems_today': bad}
    return {**cached('status', 10, make), 'working': len(now_doing())}


def now_doing():
    found = [(kind, path, since) for kind, path, since in list(app.doing.values()) if kind not in HELPERS]
    return [{'path': p, 'title': title(p), 'what': job_name(k), 'since': round(at)} for k, p, at in sorted(found, key=lambda x: x[2])]


def queue(db):
    def make():
        out = {}
        for kind, new, library in db.execute('select kind, sum(prio<=?), sum(prio>?) from jobs group by 1', (app.NEW, app.NEW)):
            if kind not in HELPERS:
                out[kind] = {'kind': kind, 'what': job_name(kind), 'new': new, 'library': library}
        return sorted(out.values(), key=lambda x: -x['new'] - x['library'])
    return cached('queue', 10, make)


def waiting(db, kind):
    rows = db.execute(f"""select path, kind, prio, tries, after from jobs where kind not in {HELPERS} {'and kind=?' if kind else ''}
        order by prio, added limit 30""", (kind,) if kind else ()).fetchall()
    return [job(*r) for r in rows]


def job(path, kind, prio, tries, after):
    return {'path': path, 'title': title(path), 'kind': kind, 'what': job_name(kind), 'new': prio <= app.NEW, 'tries': tries,
            'again': round(after) if after > time.time() else None}


def recent(db, problems, video=None):
    where, args = f'action in {PROBLEMS if problems else MADE}', []
    if video:
        where = f'action in {MADE + PROBLEMS} and (path=? or substr(path, 1, ?)=?)'
        base = os.path.splitext(video)[0] + '.'
        args = [video, len(base), base]
    out = []
    for i, at, action, path, new, note in db.execute(f"""select id, at, action, path, new_path, note from actions
            where {where} order by id desc limit 40""", args):
        kind, _, why = (note or '').partition(': ')
        tag = os.path.splitext(new)[0].rpartition('.')[2] if new else ''
        what = {'transcribed': 'Transcribed', 'translated': 'Translated', 'merged': 'Merged', 'split': 'Split'}.get(action)
        if what and tag:
            what += f' {pair(tag)}' if '+' in tag else f' {language(subs.language(tag) or tag)}'
        if action == 'skipped' and KIND.fullmatch(kind):
            what = job_name(kind)
        elif action in PROBLEMS:
            kind, why = '', {'no speech': 'no speech in it', 'kept': 'a hidden copy was changed, so it was kept'}.get(action) or note
        else:
            kind, why = '', note
        out.append({'id': i, 'at': round(at), 'title': title(path), 'path': path if kind else None, 'find': video_of(path), 'what': what or action,
                    'why': why, 'problem': action in PROBLEMS, 'kind': kind or None})
    return out


# --- Finding a video --------------------------------------------------------

def plain(text):
    return re.sub(r'[\W_]+', ' ', text.lower()).strip()


def library():
    def make():
        out = []
        for root in roots():
            try:
                out += [(plain(title(f'{root}/{e.name}/-/-') if root in app.TV else e.name), root, e.name) for e in os.scandir(root)
                        if not e.name.startswith('.')]
            except OSError as e:
                app.log.warning('could not read %s: %s', root, e)
        return out
    return cached('library', 600, make)


def search(text):
    """Folders with all the words in their name. Names that start with the text first, then the short ones."""
    words = plain(text).split()
    if not words:
        return []
    joined = ' '.join(words)
    found = [(not name.startswith(joined), len(folder), folder, root) for name, root, folder in library() if all(w in name for w in words)]
    return [{'folder': f'{root}/{folder}', 'title': re.sub(r'\s*\{[^}]*\}', '', folder), 'show': root in app.TV}
            for _, _, folder, root in sorted(found)[:40]]


def inside_root(path):
    """Only a real film or show folder, whatever the browser sends."""
    path = posixpath.normpath(path)
    return path if any(path.startswith(f'{r}/') for r in roots()) else None


def with_ending(path):
    """The video a name without its ending belongs to. The record often only has the subtitle."""
    folder, name = os.path.split(path)
    if os.path.splitext(path)[1].lower() not in subs.VIDEO_EXT and os.path.isdir(folder):
        for n in os.listdir(folder):
            if os.path.splitext(n)[0] == name and os.path.splitext(n)[1].lower() in subs.VIDEO_EXT:
                return f'{folder}/{n}'
    return path


def videos(folder):
    """Every video of a film or show, with what it has beside it."""
    out = []
    for where, folders, names in os.walk(folder):
        folders[:] = sorted(x for x in folders if not x.startswith('.'))
        for n in sorted(names):
            if n.startswith('.') or os.path.splitext(n)[1].lower() not in subs.VIDEO_EXT:
                continue
            path = os.path.join(where, n).replace('\\', '/')
            found = subs.sidecars(path, names)
            out.append({'path': path, 'name': os.path.splitext(n)[0], 'group': os.path.relpath(where, folder).replace('\\', '/').strip('.'),
                        'have': sorted({tag(s) for s in found}), 'missing': missing(found)})
    return out


def tag(s):
    return (s.lang.replace('-', '+') if app.as_pair(s.lang.replace('-', '+')) else s.lang or s.tag) + (' (forced)' if s.forced else '')


def missing(found):
    have = app.beside(found)
    return [x for x in app.ALWAYS if x not in have] + ['+'.join(p) for p in app.MERGED if subs.pair_name(*p) not in have]


def details(db, video):
    found = subs.sidecars(video)
    inside, sound = [], []
    try:
        streams = app.probe(video)
        for t in streams:
            if t['codec_type'] == 'subtitle':
                code = subs.language(t.get('tags', {}).get('language', ''))
                name = t.get('tags', {}).get('title', '')
                part = t.get('disposition', {}).get('forced') or app.PART.search(name) and not app.FULL.search(name)
                inside.append({'language': language(code) if code else 'No language', 'code': code, 'title': name,
                               'text': t.get('codec_name') in app.TEXT, 'part': bool(part)})
        sound = [language(x) if x else 'No language' for _, x in app.sounds(streams)]
    except (OSError, RuntimeError, ValueError, KeyError, app.subprocess.SubprocessError) as e:
        app.log.warning('looking inside %s: %s', video, e)
    offers = app.offers()
    have = app.beside(found)
    return {'path': video, 'title': title(video), 'missing': missing(found), 'sound': sound, 'inside': inside,
            'files': [{'name': os.path.basename(s.path), 'tag': tag(s)} for s in sorted(found, key=lambda s: s.path)],
            'jobs': [job(*r) for r in db.execute(f"""select path, kind, prio, tries, after from jobs where path=? and kind not in {HELPERS}
                order by prio, added""", (video,))],
            'working': [x for x in now_doing() if x['path'] == video],
            'recent': recent(db, False, video)[:12],
            'languages': [{'code': x, 'name': language(x)} for x in offers['always'] + offers['on_request']],
            'can_ask': [x for x in offers['on_request'] if x not in have]}


# --- Asked by the browser -----------------------------------------------------

def get(db, where, q):
    if where == '/status':
        return 200, status(db)
    if where == '/api/overview':
        return 200, {'status': status(db), 'now': now_doing(), 'queue': queue(db), 'time': round(time.time()),
                     'notices': [x for x in app.notice.values() if x]}
    if where == '/api/waiting':
        return 200, waiting(db, q.get('kind', ''))
    if where == '/api/recent':
        return 200, recent(db, q.get('problems') == '1')
    if where == '/api/search':
        return 200, search(q.get('q', ''))
    path = inside_root(q.get('path', ''))
    if where == '/api/folder' and path and os.path.isdir(path):
        return 200, videos(path)
    path = path and with_ending(path)
    if where == '/api/video' and path and app.usable(path) and os.path.isfile(path):
        return 200, details(db, path)
    return 404, {'error': 'That film or episode is not there any more.'}


def do(db, asked):
    """The buttons. Everything here only changes the queue, never a file."""
    action, video = asked['action'], inside_root(asked['path'])
    if not video or not app.usable(video):
        return 400, {'error': 'That is not a film or episode.'}
    if action == 'cancel':
        return cancel(db, video, asked.get('kind'))
    if not os.path.isfile(video):
        return 404, {'error': 'That film or episode is not there any more.'}
    if action == 'request':
        return ask(db, video, asked.get('languages') or [], asked.get('merged') or [])
    if action == 'retry':
        what, _, which = asked['kind'].partition(':')
        return ask(db, video, [which] if what == 'ask' else [], [which] if which and what in ('merge', 'duo') else [], True)
    if action == 'front':
        n = db.execute(f'update jobs set prio=?, added=1, after=0 where path=? and kind not in {HELPERS}', (app.NEW, video)).rowcount
        forget()
        app.log.info('page: %s to the front, %d jobs', video, n)
        return 200, {'message': 'Moved to the front.' if n else 'Nothing is waiting for it.'}
    return 400, {'error': 'There is no such button.'}


def ask(db, video, extra, pairs, again=False):
    if not all(isinstance(x, str) for x in [*extra, *pairs]):
        return 400, {'error': 'That is not a language.'}
    make, cannot = app.sort_requested(video, extra)
    merges, need, never = app.sort_pairs(video, pairs)
    make += [x for x in need if x not in make]
    cannot += never
    wanted = bool(missing(subs.sidecars(video))) and (again or any(x in app.WANTED or app.as_pair(x) in app.MERGED for x in [*extra, *pairs]))
    if not make and not merges and not wanted:
        return 200, {'message': f"{', '.join(map(pair, cannot))} can't be made here." if cannot else 'It has that already.'}
    app.request(db, video, False, make, merges)
    forget()
    app.log.info('page: %s, making %s', video, make + merges or 'what it is missing')
    names = ', '.join([*map(language, make), *map(pair, merges)]) or 'what it is missing'
    return 200, {'message': f'Queued: {names}.' + (f" Can't make: {', '.join(map(pair, cannot))}." if cannot else '')}


def cancel(db, video, kind):
    """Only what hasn't started: a job that is running would put its next steps back."""
    if kind is not None and not KIND.fullmatch(kind):
        return 400, {'error': 'There is no such job.'}
    busy = {k for k, p, _ in list(app.doing.values()) if p == video}
    gone = [k for k, in db.execute(f'select kind from jobs where path=? and kind not in {HELPERS}', (video,)).fetchall()
            if k not in busy and kind in (None, k)]
    for k in gone:
        db.execute('delete from jobs where path=? and kind=?', (video, k))
    if gone:
        app.record(db, 'cancelled', video, note=', '.join(gone))
        forget()
        return 200, {'message': 'Cancelled.' + (' What is being made now will still finish.' if busy and not kind else '')}
    return 200, {'message': 'It is being made now, so it has to finish.' if busy else 'It was not waiting any more.'}


def forget():
    with lock:
        kept.pop('status', None)
        kept.pop('queue', None)
