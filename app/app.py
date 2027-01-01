"""Translates subtitles, and merges two languages.

Plex, Emby and Jellyfin post here when something is played or added, and Radarr / Sonarr are asked for new files.
If a language spoken in the video has no subtitle, subgen gets the sound and returns the text, which is written here. Jobs are kept in data/state.db, and what a video still needs is always read from its folder, so a restart loses nothing."""
import contextlib
import hashlib
import http.client
import json
import logging
import os
import posixpath
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import players
import settings
import subs
import web

STATE = os.getenv('STATE_DB', '/app/data/state.db')
MOVIES, TV = settings.folders('MOVIES_FOLDERS', '/data/movies'), settings.folders('TV_FOLDERS', '/data/tv')
BACKLOG = settings.yes('BACKLOG')  # Also the videos that were there already
BACKLOG_TRANSCRIBE = settings.yes('BACKLOG_TRANSCRIBE')  # And the ones of those without any subtitle
TIDY_NAMES = settings.yes('TIDY_NAMES')  # May it rename subtitles that it didn't make?
THREADS = settings.number('THREADS', 2, 1, int)
USE_GPU = settings.yes('USE_GPU', True)
OLLAMA = settings.url('OLLAMA_URL')
OLLAMA_PULL = settings.yes('OLLAMA_PULL')  # May it have Ollama download the model?
MODEL = settings.get('OLLAMA_MODEL', 'hf.co/tencent/Hy-MT2-1.8B-GGUF:Q8_0')
# The languages Tencent lists for Hy-MT2
MODEL_KNOWS = {
    'zh': 'Chinese', 'yue': 'Cantonese', 'fr': 'French', 'pt': 'Portuguese', 'es': 'Spanish', 'ja': 'Japanese', 'tr': 'Turkish',
    'ru': 'Russian', 'ar': 'Arabic', 'ko': 'Korean', 'th': 'Thai', 'it': 'Italian', 'de': 'German', 'vi': 'Vietnamese', 'ms': 'Malay',
    'id': 'Indonesian', 'tl': 'Filipino', 'hi': 'Hindi', 'pl': 'Polish', 'cs': 'Czech', 'nl': 'Dutch', 'km': 'Khmer', 'my': 'Burmese',
    'fa': 'Persian', 'gu': 'Gujarati', 'ur': 'Urdu', 'te': 'Telugu', 'mr': 'Marathi', 'he': 'Hebrew', 'bn': 'Bengali', 'ta': 'Tamil',
    'uk': 'Ukrainian', 'bo': 'Tibetan', 'kk': 'Kazakh', 'mn': 'Mongolian', 'ug': 'Uyghur'}
SOURCES = set(MODEL_KNOWS)
ARRS = {x: settings.url(f'{x.upper()}_URL') for x in ('radarr', 'sonarr')}
FAST_MODELS = settings.get('FAST_MODELS', '/app/fast')  # en-zh/ is an Argos package, from the Dockerfile. Without it the other model does all Chinese
FAST_PAUSE = settings.number('FAST_PAUSE', 0)  # After each video, to leave more of the graphics card to others


def languages(name, default):
    """A list of languages from a setting. English is always made, as the others are translated from it."""
    return list(dict.fromkeys(subs.language(x.strip()) or x.strip().lower() for x in settings.get(name, default).split(',') if x.strip()))


ALWAYS = list(dict.fromkeys(['en', *languages('LANGUAGES_ALWAYS', 'en,zh')]))
ON_REQUEST = [x for x in languages('LANGUAGES_ON_REQUEST', '') if x not in ALWAYS]
WANTED = set(ALWAYS)


def as_pair(text):
    """('fr', 'en') for 'fr+en', the first goes on top. None if it isn't two languages."""
    halves = tuple(subs.language(x.strip()) for x in str(text).split('+'))
    return halves if len(halves) == 2 and all(halves) and halves[0] != halves[1] and not any('-' in x for x in halves) else None


MERGED = [p for p in dict.fromkeys(map(as_pair, settings.get('MERGED_ALWAYS', 'en+zh').split(','))) if p and set(p) <= WANTED]
REST = [x for x in ALWAYS if x not in ('en', 'zh')]  # Chinese has its own place in the queue
# Lower goes first. FIRST is what goes before the rest of the old library
NEW, FIRST, OLD_MERGE, OLD_HEAR, OLD_ZH, OLD_REST = 0, 1, 2, 3, 5, 6
MERGE_PAUSE = settings.number('MERGE_PAUSE', 2)  # After each merge of the old library, as Emby refreshes the video
SUBGEN = settings.url('SUBGEN_URL')
TEXT = {'subrip', 'ass', 'ssa', 'mov_text', 'webvtt', 'text'}
LINES_A_MINUTE = 4  # A track inside the video with less dialogue is only signs and songs
BY_TIME = 0.9  # Lines that must match by time, or DuoSubs compares the text instead
MIN_PAIRED = 0.5  # A merge with fewer lines in both languages is for a different cut
log = logging.getLogger('multisub')


def connect():
    c = sqlite3.connect(STATE, timeout=30, isolation_level=None)
    c.execute('pragma journal_mode=wal')
    c.executescript('''
        create table if not exists jobs(path text, kind text, prio int, added real, tries int default 0,
            after real default 0, primary key(path, kind));
        create table if not exists actions(id integer primary key, at real, action text, path text,
            new_path text, old_mtime real, note text);
        create table if not exists meta(key text primary key, value text);
        create table if not exists copies(path text primary key, video text, lang text, hash text, mtime real);
        create index if not exists jobs_order on jobs(prio, added);
        create index if not exists actions_at on actions(at);''')
    return c


def record(db, action, path, new_path=None, old_mtime=None, note=None):
    db.execute('insert into actions(at, action, path, new_path, old_mtime, note) values(?,?,?,?,?,?)',
               (time.time(), action, path, new_path, old_mtime, note))
    log.info('%s: %s%s%s', action, path, f' -> {new_path}' if new_path else '', f' ({note})' if note else '')


def add(db, path, kind, prio, order=None):
    db.execute('''insert into jobs(path, kind, prio, added) values(?,?,?,?)
        on conflict(path, kind) do update set prio=min(prio, excluded.prio), added=min(added, excluded.added), after=0, tries=0''',
               (path, kind, prio, order or time.time()))


def tell_players(db, video, prio):
    """Refresh a new or played video half a minute after its last change. The old library waits for their own scans."""
    if prio == NEW:
        db.execute('''insert into jobs(path, kind, prio, added, after) values(?, 'refresh', 0, ?, ?)
            on conflict(path, kind) do update set after=excluded.after''', (video, time.time(), time.time() + 30))


doing = {}  # What each thread works on, for the page: {thread: (kind, video, since)}


def working(kind, video):
    doing[threading.get_ident()] = (kind, video, time.time())


def drop(db, path, kind, note=None):
    db.execute('delete from jobs where path=? and kind=?', (path, kind))
    if note:
        record(db, 'skipped', path, note=f'{kind}: {note}')


def later(db, path, kind, note):
    """Try again in 10, 20, 40 minutes, then give up."""
    tries = db.execute('select tries from jobs where path=? and kind=?', (path, kind)).fetchone()
    if not tries or tries[0] >= 3:
        return drop(db, path, kind, note)
    db.execute('update jobs set tries=tries+1, after=? where path=? and kind=?',
               (time.time() + 600 * 2 ** tries[0], path, kind))


def queue_new(db, video):
    heard = db.execute("select prio, added from jobs where path=? and kind='hear'", (video,)).fetchone()
    db.execute("delete from jobs where path=? and kind='hear'", (video,))
    if heard:  # We asked subgen for it, so it keeps its place
        return queue_after(db, video, *heard)
    queue_after(db, video, NEW)


def queue_after(db, video, prio, order=None):
    """Queue what follows a transcription or English translation, at the level that one had."""
    if needs_english(video, db if prio == NEW else None):  # The others follow it
        return add(db, video, 'en', prio if prio in (NEW, FIRST) else OLD_ZH, order)
    for kind, old, wanted in (('zh', OLD_ZH, 'zh' in ALWAYS), ('merge', OLD_MERGE, MERGED)):
        if wanted:
            add(db, video, kind, prio if prio in (NEW, FIRST) else old, order)
    for lang in REST:
        if route(lang) or OLLAMA and lang in SOURCES:  # Waits if the model isn't there yet
            add(db, video, f'ask:{lang}', NEW if prio == NEW else OLD_REST, order)


def asked_for(db, video):
    return {k[4:] for k, in db.execute("select kind from jobs where path=? and kind like 'ask:%'", (video,))}


def write_new(path, text):
    """Write a file only if nothing has that name."""
    folder, name = os.path.split(path)
    tmp = os.path.join(folder, f'.{name[-60:]}.{threading.get_ident()}.tmp')  # Hidden, and not a subtitle until it is finished
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    os.chmod(tmp, 0o666)
    try:
        os.link(tmp, path)  # Fails if it exists, unlike a rename
    finally:
        os.unlink(tmp)


# --- Languages -------------------------------------------------------------

model_can = None  # Languages the local model can make, None until Ollama has answered


def route(lang):
    """What translates English into a language for the old library: 'fast', 'model' or None."""
    if lang == 'zh' and os.path.isdir(f'{FAST_MODELS}/en-zh'):
        return 'fast'
    return 'model' if lang in (model_can or ()) else None


notice = {}  # What is wrong with Ollama or subgen, for the page and the log: {name: text}


def tell(name, text=''):
    """Show a problem on the page, and log it when it changes. Nothing to say when it's over."""
    if text != notice.get(name, ''):
        notice[name] = text
        if text:
            log.warning('%s', text)


checked = 0


def check_languages(db=None):
    """Ask Ollama what it has, and say which languages of the settings can't be made. Often while it can't help us."""
    global model_can, checked
    if model_can and not notice.get('ollama') and time.time() - checked < 600:
        return False
    checked, before = time.time(), ({k: route(k) for k in ALWAYS + ON_REQUEST}, model_can)
    if not OLLAMA:
        model_can = set()
    else:
        try:
            with urllib.request.urlopen(f'{OLLAMA}/api/tags', timeout=20) as f:
                model_can = SOURCES if (MODEL if ':' in MODEL.rpartition('/')[2] else f'{MODEL}:latest') in [
                    m['name'] for m in json.load(f)['models']] else set()
            if model_can:
                tell('ollama')
            elif not OLLAMA_PULL:
                tell('ollama', f'Ollama does not have the translation model. Translations wait until it does. Run "ollama pull {MODEL}" '
                               'in it, or set OLLAMA_PULL to true.')
        except (OSError, ValueError, KeyError) as e:
            tell('ollama', f'Ollama does not answer at {OLLAMA}: {e}')
    if ({k: route(k) for k in ALWAYS + ON_REQUEST}, model_can) != before:
        for name, langs in (('always', ALWAYS[1:]), ('on request', ON_REQUEST)):
            log.info('%s: %s', name, ', '.join(f'{x} ({route(x) or ("waits for Ollama" if OLLAMA and x in SOURCES else "only from a sound track")})' for x in langs) or 'none')
        log.info('merged: %s', ', '.join('+'.join(p) for p in MERGED) or 'none')
        for x in ALWAYS + ON_REQUEST:
            if x != 'en' and not route(x) and (x not in SOURCES or not OLLAMA):
                log.warning('nothing here can translate into %s, so it is only made for videos with a sound track in it', x)
    return False


def pull_step(db):
    """Have Ollama download the model, if it may. Tried again after a while, as the disk may be full or the internet away."""
    if not OLLAMA_PULL or not OLLAMA or model_can != set():
        return False
    log.info('asking Ollama to download %s', MODEL)
    tell('ollama', 'Ollama is downloading the translation model. Translations wait until it has it.')
    try:
        r = urllib.request.Request(f'{OLLAMA}/api/pull', json.dumps({'model': MODEL, 'stream': True}).encode(), {'Content-Type': 'application/json'})
        with urllib.request.urlopen(r, timeout=600) as f:
            last = {}
            for line in f:
                last = json.loads(line)
                if 'error' in last:
                    raise OSError(last['error'])
                if last.get('total'):
                    notice['ollama'] = (f"Ollama is downloading the translation model: {last.get('completed', 0) / last['total']:.0%} of "
                                        f"{last['total'] / 1e9:.1f} GB. Translations wait until it has it.")
        if last.get('status') != 'success':
            raise OSError('it stopped before it was finished')
        log.info('Ollama has the model now')
        check_languages()
    except (OSError, ValueError) as e:
        why = e.read(300).decode(errors='replace') if isinstance(e, urllib.error.HTTPError) else e
        tell('ollama', f'Ollama could not download the translation model, and will try again in 10 minutes: {why}. To do it by hand, run '
                       f'"ollama pull {MODEL}" in it.')
        time.sleep(600)
    return False


def offers():
    """What GET /languages says, for the plugins to follow."""
    always = [x for x in ALWAYS if x == 'en' or route(x)]
    return {'always': always, 'merged': ['+'.join(p) for p in MERGED if set(p) <= set(always)], 'on_request': [x for x in ON_REQUEST if route(x)],
            'only_from_sound': [x for x in ALWAYS[1:] + ON_REQUEST if not route(x)],
            'merge_on_request': True}  # Any two of the languages above, in either order


def sort_requested(video, wanted):
    """(languages to make, languages we can't) of what a viewer asked for. Without the ones that are made anyway or are there."""
    make, cannot, have, sound = [], [], beside(subs.sidecars(video)) if os.path.exists(video) else set(), None
    for x in list(dict.fromkeys(wanted))[:10]:
        lang = subs.language(str(x).strip()) or str(x).strip().lower()
        if lang in WANTED or lang in have or lang in make:
            continue
        ok = lang in ON_REQUEST
        if ok and not route(lang):
            if sound is None:
                try:
                    sound = {t for _, t in sounds(probe(video))}
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    sound = set()
            ok = lang in sound
        (make if ok else cannot).append(lang if ok else x)
    return make, cannot


def inside_already(video, wanted):
    """The languages a viewer asked for that the video has as text inside, going by its labels. Only for the answer: the job
    looks at the text itself, and still makes it if the label was wrong."""
    try:
        return {lang for t in probe(video) if t['codec_type'] == 'subtitle' and t.get('codec_name') in TEXT
                and not t.get('disposition', {}).get('forced') and not PART.search(t.get('tags', {}).get('title', ''))
                for lang in [subs.language(t.get('tags', {}).get('language', ''))] if lang in wanted}
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError):
        return set()


def sort_pairs(video, wanted):
    """(pairs to make, languages they need first, pairs we can't) of the merged files a viewer asked for."""
    make, need, cannot = [], [], []
    have = {s.lang for s in subs.sidecars(video)} if os.path.exists(video) else set()
    for x in list(dict.fromkeys(wanted))[:10]:
        pair = as_pair(x)
        if not pair or not set(pair) <= WANTED | set(ON_REQUEST):
            cannot.append(x)
        elif pair not in MERGED and subs.pair_name(*pair) not in have and '+'.join(pair) not in make:
            more, no = sort_requested(video, pair)
            if no:
                cannot.append(x)
            else:
                make.append('+'.join(pair))
                need += [n for n in more if n not in need]
    return make, need, cannot


# --- Translation -----------------------------------------------------------

class Away(Exception):
    """Subgen or Ollama is restarting or gone, which isn't the video's fault."""


def wait_for(db, path, kind, e):
    """Keep a job for when it is back. Not counted as a try."""
    tell('subgen' if kind in ('hear', 'also') else 'ollama', f'Waiting for {e}')
    db.execute('update jobs set after=? where path=? and kind=?', (time.time() + 30, path, kind))
    return False


def post(url, body, timeout=30):
    r = urllib.request.Request(url, json.dumps(body).encode(), {'Content-Type': 'application/json'})
    with urllib.request.urlopen(r, timeout=timeout) as f:
        return json.load(f)


def source_for_english(found):
    """A subtitle to make English from. Skips English text under a foreign name (from the old Whisper model)."""
    usable = [s for s in found if s.lang in SOURCES and not s.forced and not s.number]
    for s in sorted(usable, key=lambda s: (not s.three, bool(s.flags), s.path)):
        if subs.looks_english(subs.cues(subs.read_text(s.path))) < 0.25:
            return s


def needs_english(video, db=None):
    """Must it be made from another language? With db, English inside the video is good enough."""
    found = subs.sidecars(video) if OLLAMA and os.path.exists(video) else []
    return bool(not subs.best(found, 'en') and source_for_english(found) and not (db and copied(db, video, 'en')))


def source_for_chinese(video, db=None):
    """The English to make Chinese from, None when there is Chinese already, or a reason it can't be done."""
    found = subs.sidecars(video)
    english = subs.best(found, 'en') or db and copied(db, video, 'en')
    if not english:
        return 'nothing to translate from'
    return None if subs.best(found, 'zh') or db and copied(db, video, 'zh') else english


def to_english(text):
    return translate(text, 'English')


def translate(text, language):
    """One cue, through Tencent's model. Written as a raw prompt, as Ollama's own template for it loses the text."""
    prompt = (f'<\uff5chy_begin\u2581of\u2581sentence\uff5c><\uff5chy_User\uff5c>Translate the following text into {language}. Note that '
              f'you should only output the translated result without any additional explanation:\n\n{text}<\uff5chy_Assistant\uff5c>')
    try:
        got = ask_model(prompt)
    except urllib.error.HTTPError as e:
        if b'token repeat' in e.read():
            return ''  # Panting or laughing, which it repeats for ever: leave the line out
        raise
    return ' '.join(got['response'].split())


def ask_model(prompt):
    global model_can
    try:
        return post(f'{OLLAMA}/api/generate', {
            'model': MODEL, 'stream': False, 'raw': True, 'prompt': prompt, 'keep_alive': '2m',
            'options': {'num_thread': THREADS, 'num_ctx': 2048, 'temperature': 0, 'repeat_penalty': 1.05, 'num_predict': 200,
                        'stop': ['<\uff5chy_place\u2581holder\u2581no\u25812\uff5c>', '<\uff5chy_place\u2581holder\u2581no\u25818\uff5c>']}}, 300)
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        model_can = set()  # It was removed
        raise Away('Ollama: it does not have the model any more') from e
    except urllib.error.URLError as e:
        raise Away(f'Ollama: {e.reason}') from e


def translate_lines(path, ask):
    """Every cue of a subtitle through ask(), which gets a list with each different text once."""
    found = [(start, end, subs.MARKUP.sub('', ' '.join(lines)).strip()) for start, end, lines in subs.cues(subs.read_text(path))]
    todo = list(dict.fromkeys(t for _, _, t in found if any(c.isalpha() for c in t)))
    got = ask(todo) if todo else []
    if len(got) != len(todo):
        raise ValueError(f'{len(got)} lines came back for {len(todo)}')
    known = dict(zip(todo, got))
    return [(start, end, [known.get(t, t)]) for start, end, t in found if known.get(t, t)]


def write_translation(db, video, english, lang, fast=False):
    """Returns why it wasn't made, or None."""
    began = time.time()
    out = translate_lines(english.path, (lambda ts: fast_model.translate(ts, lang)) if fast else
                          (lambda ts: [translate(t, MODEL_KNOWS[lang]) for t in ts]))
    same = {(c[0], c[2][0]) for c in out if len(c[2][0]) > 12} & {
        (a, subs.MARKUP.sub('', ' '.join(t)).strip()) for a, _, t in subs.cues(subs.read_text(english.path))}
    if len(out) < 3 or len(same) > len(out) * 0.3:
        return 'the translation is mostly still English'
    path = f'{os.path.splitext(video)[0]}.{'zh-hans' if lang == 'zh' else subs.file_code(lang)}.srt'
    write_new(path, subs.to_srt(out))
    record(db, 'translated', english.path, path, note=f"{'fast' if fast else MODEL}, {len(out)} cues in {time.time() - began:.0f}s")


def model_video(db, video, lang, new=False):
    """Make a language from the English with the local model. Returns why not, or None."""
    found = subs.sidecars(video)
    if subs.best(found, lang):
        return None  # Its sound track was transcribed
    if new and copied(db, video, lang):
        return 'it is inside the video already'
    english = subs.best(found, 'en') or new and copied(db, video, 'en')
    if not english:
        return 'no English to translate from'
    if lang not in (model_can or ()):
        return 'nothing here can translate into it'
    return write_translation(db, video, english, lang)


def make_chinese(db, video, english, new):
    """The better one for new videos, and for all if there is no fast one. Returns why it wasn't made, or None."""
    fast = route('zh') == 'fast'
    if not fast:
        return write_translation(db, video, english, 'zh')
    if new and 'zh' in (model_can or ()):
        try:
            return write_translation(db, video, english, 'zh')
        except FileExistsError:
            raise
        except Exception as e:
            log.warning('the local model could not translate %s, so the fast one does: %s', video, e)
    return write_translation(db, video, english, 'zh', True)


def chinese_step(db, new):
    """New, played and asked for videos, or the old library."""
    if not (new or BACKLOG) or not route('zh'):
        return False
    job = db.execute(f"""select path, prio, added from jobs where kind='zh' and after<? and prio{'<=' if new else '>'}?
        order by prio, added limit 1""", (time.time(), NEW)).fetchone()
    if not job:
        return False
    path, prio, order = job
    working('zh', path)
    try:
        if os.path.exists(path) and needs_english(path, db if new else None):  # english_step does this one, then queues the Chinese again
            add(db, path, 'en', prio, order)
            note = None
        else:
            note = source_for_chinese(path, db if new else None) if os.path.exists(path) else 'the video is gone'
            if isinstance(note, subs.Sub):
                note = make_chinese(db, path, note, new)
                if note is None:
                    tell_players(db, path, prio)
                    if any('zh' in p for p in MERGED):
                        add(db, path, 'merge', prio, order)
    except Away as e:
        return wait_for(db, path, 'zh', e)
    except Exception as e:
        log.exception('translating %s', path)
        later(db, path, 'zh', f'error: {e}')
        if not new:  # All would fail on a full card, and after a few tries each the whole library would be dropped
            fast_model.failed += 1
            time.sleep(min(60 * fast_model.failed, 900))
        return True
    drop(db, path, 'zh', note)
    if not new:
        fast_model.failed = 0
        time.sleep(FAST_PAUSE)
    return True


def fast_step(db):
    """Chinese for the old library, beside the local model."""
    return route('zh') == 'fast' and chinese_step(db, False)


def ask_step(db, lowest=OLD_REST):
    """Languages for the local model: asked for by a viewer, or always made. After the others of that video."""
    if not model_can:
        return False
    job = db.execute("""select path, kind, prio from jobs where kind like 'ask:%' and after<? and prio<=?
        and path not in (select path from jobs where kind in ('hear', 'also', 'en', 'zh')) order by prio, added limit 1""",
                     (time.time(), lowest if BACKLOG else NEW)).fetchone()
    if not job:
        return False
    path, kind, prio = job
    working(kind, path)
    try:
        note = model_video(db, path, kind[4:], prio == NEW) if os.path.exists(path) else 'the video is gone'
    except Away as e:
        return wait_for(db, path, kind, e)
    except Exception as e:
        log.exception('translating %s', path)
        later(db, path, kind, f'error: {e}')
        return True
    if note is None:
        tell_players(db, path, prio)
        if any(kind[4:] in p for p in MERGED):
            add(db, path, 'merge', prio)
    drop(db, path, kind, note)
    return True


def model_step(db):
    """One user of the local model at a time: English and Chinese for new videos, then what viewers asked for, then the old library."""
    return (english_step(db, NEW) or chinese_step(db, True) or ask_step(db, NEW) or english_step(db) or ask_step(db)
            or route('zh') == 'model' and chinese_step(db, False))  # Without the fast one


def english_video(db, video):
    """Returns why no English was made, or None."""
    found = subs.sidecars(video)
    if subs.best(found, 'en'):
        return None
    source = source_for_english(found)
    if not source:
        return 'nothing to translate from'
    began = time.time()
    out = translate_lines(source.path, lambda ts: [to_english(t) for t in ts])
    if subs.looks_english(out) < 0.15:
        return 'the translation is not English'
    path = f'{os.path.splitext(video)[0]}.en.srt'
    write_new(path, subs.to_srt(out))
    record(db, 'translated', source.path, path, note=f'{MODEL}, {len(out)} cues in {time.time() - began:.0f}s')


def english_step(db, lowest=OLD_REST):
    if not model_can:
        return False
    job = db.execute('''select path, prio, added from jobs where kind='en' and after<? and prio<=?
        and path not in (select path from jobs where kind in ('hear', 'also')) order by prio, added limit 1''',
                     (time.time(), lowest if BACKLOG else NEW)).fetchone()
    if not job:
        return False
    path, prio, order = job
    working('en', path)
    try:
        note = english_video(db, path) if os.path.exists(path) else 'the video is gone'
    except Away as e:
        return wait_for(db, path, 'en', e)
    except Exception as e:
        log.exception('translating %s', path)
        later(db, path, 'en', f'error: {e}')
        return True
    if note is None:
        tell_players(db, path, prio)
        queue_after(db, path, prio, order)
    drop(db, path, 'en', note)
    return True


# --- Merging ---------------------------------------------------------------

class Child:
    """A program that keeps a model on the graphics card. Started for the first question, and closed after 5 minutes without
    one, which gives its memory on the card back. Gets and answers one line of JSON at a time."""
    IDLE, LONGEST = 300, 3600
    command, settings = [], {}

    def __init__(self):
        self.lock, self.process, self.timer = threading.Lock(), None, None

    def close(self, process):
        process.kill()
        process.wait()
        for f in (process.stdin, process.stdout):
            with contextlib.suppress(OSError):
                f.close()

    def idle(self, process):
        """Closes the one it was meant for, as a new one may have started since."""
        with self.lock:
            if self.process is process:
                self.process = None
                self.close(process)

    def ask(self, question):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            if self.process is None or self.process.poll() is not None:
                self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding='utf-8',
                                                env={**{k: v for k, v in os.environ.items() if not k.endswith(('_TOKEN', '_API_KEY'))},
                                                     'CUDA_CACHE_PATH': '/app/cache/cuda', 'THREADS': str(THREADS), 'USE_GPU': str(USE_GPU).lower(),
                                                     'RAYON_NUM_THREADS': str(THREADS), 'OMP_NUM_THREADS': str(THREADS), **self.settings})
            p = self.process
            stuck = threading.Timer(self.LONGEST, p.kill)
            stuck.daemon = True
            stuck.start()
            try:
                p.stdin.write(json.dumps(question) + '\n')
                p.stdin.flush()
                answer = json.loads(p.stdout.readline() or '{"error": "it stopped"}')
            except (OSError, ValueError) as e:
                answer = {'error': f'it stopped: {e}'}
            finally:
                stuck.cancel()
            if 'error' in answer:
                self.process = None
                self.close(p)
                raise RuntimeError(answer['error'])
            self.timer = threading.Timer(self.IDLE, self.idle, [p])
            self.timer.daemon = True
            self.timer.start()
        return answer


class Matcher(Child):
    """Pairs lines by what they mean: matcher/, which is DuoSubs in Rust. About 10 seconds a film on the graphics card, and
    some minutes without it."""
    command = [os.getenv('MATCHER', '/app/matcher/matcher'), os.getenv('MATCHER_MODEL', '/app/matcher/model')]
    settings = {'LD_LIBRARY_PATH': '/app/matcher/lib', 'ORT_DYLIB_PATH': '/app/matcher/lib/libonnxruntime.so'}

    def merge(self, top, bottom):
        answer = self.ask({'top': subs.read_text(top), 'bottom': subs.read_text(bottom)})
        if 'refused' in answer:
            log.info('not one video: %s, %s and %s', answer['refused'], top, bottom)
            return [], 0.0
        log.info('matched on the %s in %.0f seconds', answer['on'], answer['seconds'])
        return [(a, b, [x for x in (t, u) if x]) for a, b, t, u in answer['cues']], answer['paired']


class Fast(Child):
    """A smaller model, a whole subtitle at once: fast.py."""
    LONGEST = 600
    command = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fast.py'), FAST_MODELS]
    settings = {'LD_LIBRARY_PATH': '/app/fast-lib'}
    failed = 0  # In a row

    def translate(self, texts, lang):
        return self.ask({'to': lang, 'lines': texts})['lines']


fast_model = Fast()
matcher = Matcher()


def split_if_dual(db, chinese, video):
    """Rename a Chinese + English file to .en-zh.en+zh, and leave its Chinese lines under the old name."""
    half = subs.split_dual(subs.cues(subs.read_text(chinese.path)))
    pair = subs.pair_path(video)
    if half is None or not TIDY_NAMES or any(s.lang == 'en-zh' for s in subs.sidecars(video)):
        return False
    old = os.stat(chinese.path)
    os.link(chinese.path, pair)
    os.unlink(chinese.path)
    write_new(chinese.path, subs.to_srt(half))
    os.utime(chinese.path, (old.st_atime, old.st_mtime))
    record(db, 'split', chinese.path, pair, old.st_mtime)
    return True


def log_mismatch(english, chinese, matched):
    """List a pair that doesn't match by time, once. Probably downloaded: to compare with a generated one later."""
    path = os.path.join(os.path.dirname(STATE), 'not-matched.tsv')
    pair = f'\t{english}\t{chinese}\n'
    with open(path, 'a+', encoding='utf-8', newline='\n') as f:
        f.seek(0)
        old = f.read()
        if pair not in old:
            f.write(('' if old else 'matched\tenglish\tchinese\n') + f'{matched:.0%}{pair}')


SLOW = 'needs DuoSubs'


def merge_video(db, video, slow=True, pair=('en', 'zh'), new=False):
    """Returns why it wasn't merged, or None."""
    found = subs.sidecars(video)
    name = subs.pair_name(*pair)
    if any(s.lang == name for s in found):
        return None
    chinese = subs.best(found, 'zh') if 'zh' in pair else None
    if chinese and split_if_dual(db, chinese, video):
        found = subs.sidecars(video)
        if name == 'en-zh':
            return None  # That was the merged file
    if chinese and not TIDY_NAMES and subs.split_dual(subs.cues(subs.read_text(chinese.path))) is not None:
        return 'the Chinese subtitle already holds another language too'
    files = [subs.best(found, x) or new and copied(db, video, x) for x in pair]
    if not all(files):
        return None  # Comes back when a translation finishes
    top, bottom = texts = [subs.cues(subs.read_text(s.path)) for s in files]
    if min(map(len, texts)) < 5:
        return 'too few lines'
    text, path = dict(zip(pair, texts)), dict(zip(pair, (s.path for s in files)))
    if 'zh' in pair and subs.looks_chinese(text['zh']) < 0.15:
        return 'the Chinese subtitle holds another language'
    if 'en' in pair and subs.looks_english(text['en']) < 0.15:
        return 'the English subtitle holds another language'
    out, matched = subs.merge_by_time(top, bottom)
    how = f'by time, {matched:.0%} matched'
    if subs.same_timing(top, bottom):
        out, how = subs.merge_same(top, bottom), 'same timing'
    elif matched < BY_TIME:
        if set(pair) == {'en', 'zh'} and not any(os.path.basename(s.path).startswith('.') for s in files):
            log_mismatch(path['en'], path['zh'], matched)
        if not slow:
            return SLOW
        out, paired = matcher.merge(*(s.path for s in files))
        how = f'DuoSubs, {paired:.0%} paired'
        if paired < MIN_PAIRED:
            return f'only {paired:.0%} of the lines match, probably different cuts'
    new = subs.pair_path(video, *pair)
    write_new(new, subs.to_srt(out))
    record(db, 'merged', video, new, note=how)


def merge_step(db, kind='merge'):
    """The usual pairs have one job, and each pair that was asked for has its own: 'merge:fr+en'. That one waits for its languages."""
    job = db.execute("""select path, prio, added, kind from jobs where after<? and prio<=? and (kind=? or kind like ? and path not in
        (select path from jobs where kind in ('hear', 'also', 'en', 'zh') or kind like 'ask:%')) order by prio, added limit 1""",
                     (time.time(), OLD_REST if BACKLOG else NEW, kind, f'{kind}:%')).fetchone()
    if not job:
        return False
    slow = kind == 'duo'
    path, prio, order, kind = job
    asked = kind.partition(':')[2]
    working(kind, path)
    try:
        notes = ([merge_video(db, path, slow, p, prio == NEW) for p in ([as_pair(asked)] if asked else MERGED)]
                 if os.path.exists(path) else ['the video is gone'])
        if SLOW in notes:
            add(db, path, f'duo:{asked}' if asked else 'duo', prio, order)
        elif asked and notes == [None] and not any(s.lang == asked.replace('+', '-') for s in subs.sidecars(path)):
            notes = ['one of its languages could not be made']
        if None in notes:
            tell_players(db, path, prio)
        note = '; '.join(n for n in notes if n and n != SLOW) or None
        drop(db, path, kind, note)
        if prio >= OLD_MERGE:
            time.sleep(MERGE_PAUSE)
    except Exception as e:
        log.exception('merging %s', path)
        later(db, path, kind, f'error: {e}')
    return True


def duo_step(db):
    """The pairs that don't match by time. Slower, so apart from the quick ones."""
    return merge_step(db, 'duo')


# --- Subtitles inside the video ----------------------------------------------

copy_lock, idle = threading.Lock(), set()
SIMPLE, TRAD = set('这个们吗么说来对没时会过还为样话见师'), set('這個們嗎麼說來對沒時會過還為樣話見師')


def take_text(video, track):
    """A text subtitle track, as .ass so that signs can be told from dialogue."""
    r = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-threads', str(THREADS), '-i', video, '-map', f'0:{track}', '-f', 'ass', '-'],
                       capture_output=True, encoding='utf-8', errors='replace', timeout=1800)
    if r.returncode:
        raise RuntimeError(f'ffmpeg: {r.stderr.strip()[-200:]}')
    return r.stdout


def dialogue(ass):
    """The spoken lines of an .ass subtitle as (start, end, text), without signs, karaoke and styling."""
    for line in ass.splitlines():
        part = line.split(',', 9)
        if line.startswith('Dialogue:') and len(part) == 10 and not PLACED.search(part[9]) and not PART.search(part[3].replace('_', ' ')):
            text = subs.MARKUP.sub('', part[9]).replace('\\h', ' ').strip()
            if text:
                yield part[1], part[2], text


def from_ass(ass):
    def ms(t):
        h, m, s = t.strip().split(':')
        return round((int(h) * 3600 + int(m) * 60 + float(s)) * 1000)
    out = [(ms(a), ms(b), [x.strip() for x in re.split(r'\\[Nn]', t) if x.strip()]) for a, b, t in dict.fromkeys(dialogue(ass))]
    return sorted((c for c in out if c[2] and c[1] > c[0]), key=lambda c: c[:2])


def wrong_text(items, lang):
    """Why a track can't be what its label says, or None."""
    if len(items) < 5:
        return 'too few lines'
    if lang == 'en' and subs.looks_english(items) < 0.15 or lang == 'zh' and subs.looks_chinese(items) < 0.15:
        return 'it holds another language'
    text = ''.join(''.join(c[2]) for c in items)
    if lang == 'zh' and sum(c in TRAD for c in text) > sum(c in SIMPLE for c in text):
        return 'it is Traditional Chinese'


def digest(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def copied(db, video, lang):
    """The full subtitle inside a video, as a hidden file beside it that nothing takes for the video's.
    None if there isn't one. clean_step removes it when the video has nothing left to do."""
    with copy_lock:
        row = db.execute('select path from copies where video=? and lang=?', (video, lang)).fetchone()
        if row and os.path.exists(row[0]):
            return subs.Sub(row[0], [lang])
        try:
            found = [t for t in probe(video) if t['codec_type'] == 'subtitle' and t.get('codec_name') in TEXT
                     and subs.language(t.get('tags', {}).get('language', '')) == lang]
            for t in sorted(found, key=lambda t: (bool(t['disposition'].get('hearing_impaired')) or 'sdh' in t.get('tags', {}).get('title', '').lower(),
                                                  t['index'])):
                key = f"not usable {t['index']} {os.stat(video).st_mtime} {video}"
                if db.execute('select 1 from meta where key=?', (key,)).fetchone() or not is_full(db, video, t):
                    continue
                items = from_ass(take_text(video, t['index']))
                why = wrong_text(items, lang)
                if why:
                    db.execute('insert or replace into meta values(?,?)', (key, why))
                    log.info('track %s of %s is not usable as %s: %s', t['index'], video, lang, why)
                    continue
                folder, name = os.path.split(os.path.splitext(video)[0])
                path = f"{folder}/.{name[-40:]}.{hashlib.sha256(name.encode()).hexdigest()[:8]}.inside{t['index']}.{lang}.srt"
                text = subs.to_srt(items)
                db.execute('insert or replace into copies values(?,?,?,?,null)', (path, video, lang, hashlib.sha256(text.encode()).hexdigest()))
                write_new(path, text)
                db.execute('update copies set mtime=? where path=?', (os.stat(path).st_mtime, path))
                log.info('copied track %s (%s) out of %s, %d cues', t['index'], lang, video, len(items))
                return subs.Sub(path, [lang])
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as e:
            log.warning('looking for %s inside %s: %s', lang, video, e)
    return None


def clean_step(db):
    """Remove the hidden copies of a video that has nothing left to do, unless someone changed them."""
    for path, video, want, mtime in db.execute('select path, video, hash, mtime from copies').fetchall():
        if db.execute("select 1 from jobs where path=? and prio=? and kind!='refresh'", (video, NEW)).fetchone():
            idle.discard(path)
        elif path not in idle:
            idle.add(path)  # Only the next time: a step may be between two jobs now
        else:
            with copy_lock:
                if os.path.exists(path):
                    if digest(path) == want and mtime in (None, os.stat(path).st_mtime):
                        os.unlink(path)
                        log.info('removed the copy %s', path)
                    else:
                        record(db, 'kept', path, note='the hidden copy was changed by something else')
                db.execute('delete from copies where path=?', (path,))
            idle.discard(path)
    return False


# --- Transcription ----------------------------------------------------------

hearing, hearing_lock = set(), threading.Lock()
subgen_lock = threading.Lock()  # A second one at once loads the model again, and runs out of graphics memory beside Tdarr


def tidy(db, video):
    """Rename three letter names (.chi.srt) to .zh.srt, unless that language is there already."""
    found = subs.sidecars(video) if TIDY_NAMES else []
    for s in found:
        to = subs.short_name(s.path)
        if to and not any(o is not s and o.lang == s.lang and o.flags == s.flags for o in found):
            os.link(s.path, to)
            os.unlink(s.path)
            record(db, 'renamed', s.path, to, note='two letter name')


def probe(video):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries',
                        'stream=index,codec_type,codec_name:stream_tags=language,title:stream_disposition=default,comment,forced,visual_impaired',
                        '-of', 'json', video], capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise RuntimeError(f'ffprobe: {r.stderr.strip()[-200:]}')
    return json.loads(r.stdout).get('streams', [])


def sounds(streams):
    """[(track number, language)], the main sound first and one for each language. '' when a track doesn't say its language."""
    def flag(t, name):
        return t.get('disposition', {}).get(name)

    def extra(t):
        title = t.get('tags', {}).get('title', '').lower()
        return bool(flag(t, 'comment') or flag(t, 'visual_impaired') or 'commentary' in title or 'descripti' in title)
    found = [t for t in streams if t['codec_type'] == 'audio']
    found = [t for t in found if not extra(t)] or found[:1]
    out = []
    for t in sorted(found, key=lambda t: (not flag(t, 'default'), t['index'])):
        lang = subs.language(t.get('tags', {}).get('language', ''))
        if not lang or lang not in [x for _, x in out]:
            out.append((t['index'], lang))
    return out


def beside(found):
    """Languages with a full subtitle file beside the video."""
    have = {s.lang or s.tag for s in found if not s.forced and not s.number}
    return have | ({'zh'} if 'zh-hant' in have else set())


PART = re.compile(r'\b(signs?|songs?|lyrics|karaoke|forced|commentary)\b', re.I)
FULL = re.compile(r'\b(full|dialog(ue)?s?|sdh|cc)\b', re.I)
PLACED = re.compile(r'\\(pos|move|org|clip|iclip|p[1-9]|k[fo]?\d)')  # Text put over a sign, or karaoke


def spoken_lines(ass):
    """How many lines of an .ass subtitle are plain dialogue, not signs or karaoke."""
    return len({(a, b) for a, b, _ in dialogue(ass)})


def is_full(db, video, t):
    """Is a subtitle track inside the video the whole dialogue? Anime often has one with only the signs and songs."""
    title = t.get('tags', {}).get('title', '')
    if t.get('disposition', {}).get('forced') or PART.search(title) and not FULL.search(title):
        return False
    if FULL.search(title) or t.get('codec_name') not in TEXT:  # Pictures can't be counted
        return True
    key = f"inside {t['index']} {os.stat(video).st_mtime} {video}"
    known = db.execute('select value from meta where key=?', (key,)).fetchone()
    if not known:
        known = (str(spoken_lines(take_text(video, t['index'])) / max(1, length(video) / 60)),)
        db.execute('insert or replace into meta values(?,?)', (key, known[0]))
    return float(known[0]) >= LINES_A_MINUTE


def is_inside(db, video, streams, lang):
    found = [t for t in streams if t['codec_type'] == 'subtitle'
             and (subs.language(t.get('tags', {}).get('language', '')) or t.get('tags', {}).get('language')) == lang]
    return any(is_full(db, video, t) for t in found)


def ask_subgen(sound, lang):
    """Send a sound file, wait, and return (language, cues)."""
    mark = f'----{time.time_ns()}'
    head = (f'--{mark}\r\nContent-Disposition: form-data; name="audio_file"; filename="sound.flac"\r\n'
            'Content-Type: audio/flac\r\n\r\n').encode()
    tail = f'\r\n--{mark}--\r\n'.encode()
    q = urllib.parse.urlencode({'task': 'transcribe', 'output': 'json', 'encode': 'true', **({'language': lang} if lang else {})})
    u = urllib.parse.urlsplit(SUBGEN)
    c = (http.client.HTTPSConnection if u.scheme == 'https' else http.client.HTTPConnection)(u.hostname, u.port, timeout=4 * 3600)
    subgen_lock.acquire()
    try:
        c.putrequest('POST', f'{u.path}/asr?{q}')
        c.putheader('Content-Type', f'multipart/form-data; boundary={mark}')
        c.putheader('Content-Length', str(len(head) + os.path.getsize(sound) + len(tail)))
        c.endheaders()
        c.send(head)
        with open(sound, 'rb') as f:
            c.send(f)
        c.send(tail)
        r = c.getresponse()
        got = json.loads(r.read())
    except (OSError, http.client.HTTPException) as e:
        raise Away(f'subgen: {e}') from e
    finally:
        c.close()
        subgen_lock.release()
    tell('subgen')
    if r.status != 200 or 'segments' not in got:
        raise RuntimeError(f"subgen: {got.get('message') or got}"[:300])
    lines = [(round(s['start'] * 1000), round(s['end'] * 1000), [x for x in s['text'].strip().split('\n') if x.strip()])
             for s in got['segments']]
    return got.get('language') or lang, [c for c in lines if c[2]]


def take_sound(video, track, to, *where):
    # Silence is added up to the first sound, so times count from the start of the video
    r = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-threads', str(THREADS), *where, '-i', video, '-map', f'0:{track}', '-ac', '1',
                        '-ar', '16000', '-af', 'aresample=async=1:first_pts=0', to], capture_output=True, text=True, timeout=3600)
    if r.returncode:
        raise RuntimeError(f'ffmpeg: {r.stderr.strip()[-200:]}')


def length(video):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', video],
                       capture_output=True, text=True, timeout=120)
    return float(r.stdout.strip() or 0)


def spoken_language(video, track, folder):
    """Listen in up to five places, until three agree. Subgen only hears the first half minute, often titles and music, and
    then writes made-up English for a whole foreign film. '' if nobody speaks."""
    votes, seconds = {}, length(video)
    for part in (0.3, 0.45, 0.6, 0.15, 0.75):
        take_sound(video, track, f'{folder}/part.flac', '-ss', str(int(seconds * part)), '-t', '30')
        lang, lines = ask_subgen(f'{folder}/part.flac', '')
        letters = sum(len(x) for c in lines for x in c[2])
        if letters:
            n, most = votes.get(lang, (0, 0))
            votes[lang] = n + 1, most + letters
            if n == 2:
                break
    log.info('spoken in %s: %s', video, votes)
    return max(votes, key=votes.get) if votes else ''


def label(db, video, track):
    """The language of a track that doesn't say, remembered for as long as the video stays the same."""
    key = f'sound {track} {os.stat(video).st_mtime} {video}'
    known = db.execute('select value from meta where key=?', (key,)).fetchone()
    if known:
        return known[0]
    with tempfile.TemporaryDirectory() as tmp:
        lang = spoken_language(video, track, tmp)
    lang = 'zh' if lang == 'yue' else subs.language(lang) or lang
    db.execute('insert or replace into meta values(?,?)', (key, lang))
    return lang


def to_hear(db, video, new=False):
    """[(track, language, is it the main one)] for every wanted language spoken in the video that has no subtitle.
    The main one in any language, if there is nothing else to make English from."""
    if not SUBGEN:
        return []
    streams, found = probe(video), subs.sidecars(video)
    have, out = beside(found), []
    for n, (track, lang) in enumerate(sounds(streams)):
        lang = lang or label(db, video, track)
        if db.execute("select 1 from actions where action='no speech' and path=? and old_mtime=? and note=?",
                      (video, os.stat(video).st_mtime, str(track))).fetchone():
            continue
        if lang in [x for _, x, _ in out] or (lang in have if lang else have) or lang and is_inside(db, video, streams, lang):
            continue
        out.append((track, lang, n == 0))
    source = ('en' in have or source_for_english(found) or any(lang == 'en' for _, lang, _ in out)
              or new and any(main for _, _, main in out) and copied(db, video, 'en'))
    wanted = WANTED | asked_for(db, video)
    return [x for x in out if x[1] in wanted or x[2] and not source]


def hear_video(db, video, track, lang):
    """Write a subtitle of one track. Returns why not, or None."""
    changed, began = os.stat(video).st_mtime, time.time()
    with tempfile.TemporaryDirectory() as tmp:
        take_sound(video, track, f'{tmp}/sound.flac')
        spoken, lines = ask_subgen(f'{tmp}/sound.flac', lang)
    if not os.path.exists(video):
        return 'the video went away meanwhile'
    if not lines or not lang:  # Never again: without a language we couldn't tell that it's done
        record(db, 'no speech', video, old_mtime=changed, note=str(track))
    if not lines:
        return 'no speech'
    path = f'{os.path.splitext(video)[0]}.{subs.file_code(lang or spoken)}.srt'
    write_new(path, subs.to_srt(lines))
    record(db, 'transcribed', video, path, note=f'{lang or spoken}, track {track}, {len(lines)} cues in {time.time() - began:.0f}s')


def hear_step(db, kinds=('hear', 'also')):
    """One video at a time in each lane. 'hear' does the main sound, then 'also' does the other languages one by one, after
    the main sound of other new videos. Translating waits for all of them, as a transcript is better than a translation."""
    with hearing_lock:
        busy = list(hearing)
        job = db.execute(f"""select path, kind, prio, added from jobs where kind in ({','.join('?' * len(kinds))}) and after<? and prio<=?
            and path not in ({','.join('?' * len(busy))}) order by prio, kind='also', added limit 1""",
                         (*kinds, time.time(), OLD_REST if BACKLOG and 'also' in kinds else NEW, *busy)).fetchone()
        if not job:
            return False
        path, kind, prio, order = job
        hearing.add(path)
    working(kind, path)
    try:
        more, note = [], 'the video is gone'
        if os.path.exists(path):
            tidy(db, path)
            more, note = to_hear(db, path, prio == NEW), None
            if more and (kind == 'also' or more[0][2]):
                note = hear_video(db, path, *more.pop(0)[:2])
                prio = (db.execute('select prio from jobs where path=? and kind=?', (path, kind)).fetchone() or (prio,))[0]  # Played meanwhile
                if note is None:
                    tell_players(db, path, prio)
        if more:
            add(db, path, 'also', prio, order)
        elif os.path.exists(path):
            queue_after(db, path, prio, order)
        if kind == 'hear' or not more:
            drop(db, path, kind, note)  # Last, so that what waits for this doesn't start too early
        elif note:
            record(db, 'skipped', path, note=f'{kind}: {note}')
    except Away as e:
        return wait_for(db, path, kind, e)
    except Exception as e:
        log.warning('listening to %s: %s', path, e)
        later(db, path, kind, f'error: {e}')
        if not db.execute('select 1 from jobs where path=? and kind=?', (path, kind)).fetchone() and os.path.exists(path):
            queue_after(db, path, prio, order)  # Gave up: go on with what there is
    finally:
        with hearing_lock:
            hearing.discard(path)
    return True


def hear_new_step(db):
    """A second lane for the main sound of new and played videos: they wait for the one subgen is doing now, never for more."""
    return hear_step(db, ('hear',))


def find_step(db):
    """Plex only sends its own number for a video. Asked again here if it was too busy to say which file that is."""
    job = db.execute("select path, added from jobs where kind='find' and after<? limit 1", (time.time(),)).fetchone()
    if not job:
        return False
    try:
        video = players.plex_file(job[0])
        drop(db, job[0], 'find')
        if video and usable(video):
            request(db, video, job[1] == 1)
            log.info('/plex, found later: %s', video)
    except Exception as e:
        log.warning('asking Plex about %s: %s', job[0], e)
        later(db, job[0], 'find', f'error: {e}')
        db.execute("update jobs set after=? where path=? and kind='find'", (time.time() + 30, job[0]))
    return True


def refresh_step(db):
    job = db.execute("select path from jobs where kind='refresh' and after<? limit 1", (time.time(),)).fetchone()
    if not job:
        return False
    try:
        players.refresh(job[0])
        drop(db, job[0], 'refresh')
        log.info('refreshed %s', job[0])
    except Exception as e:
        log.warning('refreshing %s: %s', job[0], e)
        later(db, job[0], 'refresh', f'error: {e}')
    return True


# --- New files -------------------------------------------------------------

def request(db, video, played=False, extra=(), pairs=()):
    """A video was added or played. What it needs is decided when its turn comes, and it has one job however often it's asked."""
    order = 1 if played else None
    add(db, video, 'hear', NEW, order)
    for lang in extra:
        add(db, video, f'ask:{lang}', NEW, order)
    for pair in pairs:
        add(db, video, f'merge:{pair}', NEW, order)


def usable(video):
    return video.startswith(tuple(f'{x}/' for x in MOVIES + TV)) and os.path.splitext(video)[1].lower() in subs.VIDEO_EXT


strange = set()


def known_place(video, who):
    """Is it a video we can find? Says so once for each folder if not, as the paths are easy to get wrong."""
    if os.path.splitext(video)[1].lower() not in subs.VIDEO_EXT:
        return False
    folder = '/'.join(video.split('/')[:3])
    if usable(video) and os.path.exists(video):
        return True
    if folder not in strange:
        strange.add(folder)
        log.warning('%s has a video that is not here: %s. Check the folders of this container, and PATH_MAP if it calls them something else. '
                    'Said once for everything in %s', who or 'something', video, folder)
    return usable(video)


def missing_jobs(found):
    """[(kind, prio)] that a video of the old library still needs."""
    en, have = subs.best(found, 'en'), beside(found)
    if not en:
        return [('en', OLD_ZH)] if OLLAMA and source_for_english(found) else [] if found or not (BACKLOG_TRANSCRIBE and SUBGEN) else [('hear', OLD_HEAR)]
    out = [('zh', OLD_ZH)] if 'zh' in ALWAYS and not subs.best(found, 'zh') else []
    out += [(f'ask:{x}', OLD_REST) for x in REST if x not in have and x in SOURCES and OLLAMA]
    return out + ([('merge', OLD_MERGE)] if any(subs.pair_name(*p) not in have and all(subs.best(found, x) for x in p) for p in MERGED) else [])


def library_step(db):
    """Look through the old library once a month. What was given up on is left alone until the video changes."""
    last = db.execute("select value from meta where key='library'").fetchone()
    if not BACKLOG or last and time.time() - float(last[0]) < 30 * 86400:
        return False
    began, videos, added = time.time(), 0, 0
    gave_up = {}
    for path, note, at in db.execute("select path, note, at from actions where action in ('skipped', 'no speech')"):
        kind = note.split(':')[0] if note and ':' in note else 'hear'
        gave_up.setdefault(path, {})['merge' if kind == 'duo' else kind] = at
    for root in MOVIES + TV:
        for folder, folders, names in os.walk(root):
            folders[:] = [x for x in folders if not x.startswith('.')]
            for n in names:
                if n.startswith('.') or os.path.splitext(n)[1].lower() not in subs.VIDEO_EXT:
                    continue
                video, videos = f'{folder}/{n}', videos + 1
                for kind, prio in missing_jobs(subs.sidecars(video, names)):
                    old = gave_up.get(video, {}).get(kind)
                    with contextlib.suppress(OSError):
                        if old and os.stat(video).st_mtime < old:
                            continue
                        if not db.execute("select 1 from jobs where path=? and kind=?", (video, kind)).fetchone():
                            add(db, video, kind, prio)
                            added += 1
    db.execute("insert or replace into meta values('library', ?)", (time.time(),))
    log.info('looked through the library in %.0f minutes: %d videos, %d new jobs', (time.time() - began) / 60, videos, added)
    return False


def imports(db):
    for name, url in ARRS.items():
        if not url:
            continue
        key = settings.get(f'{name.upper()}_API_KEY')
        now = datetime.now(timezone.utc)
        since = db.execute('select value from meta where key=?', (name,)).fetchone()
        since = since[0] if since else (now - timedelta(hours=1)).isoformat()
        q = urllib.parse.urlencode({'date': since, 'eventType': 'downloadFolderImported'})
        r = urllib.request.Request(f'{url}/api/v3/history/since?{q}', headers={'X-Api-Key': key})
        with urllib.request.urlopen(r, timeout=60) as f:
            paths = {settings.ours(h['data']['importedPath'], name) for h in json.load(f) if h['data'].get('importedPath')}
        for p in paths:
            if known_place(p, name):
                request(db, p)
        db.execute('insert or replace into meta values(?,?)', (name, (now - timedelta(minutes=5)).isoformat()))
        log.info('%s: %d new', name, len(paths))


class Handler(BaseHTTPRequestHandler):
    def send(self, code, kind, data, **headers):
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(data)))
        for k, v in headers.items():
            self.send_header(k.replace('_', '-'), v)
        self.end_headers()
        self.wfile.write(data)

    def reply(self, code, body):
        self.send(code, 'application/json', json.dumps(body, indent=1).encode(), Cache_Control='no-store')

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        where = url.path.rstrip('/')
        if where == '/languages':
            return self.reply(200, offers())
        if not where and 'text/html' in self.headers.get('Accept', ''):  # A browser. Anything else still gets the numbers below
            return self.send(200, 'text/html; charset=utf-8', web.page(), **web.HEADERS)
        if where == '/health':
            return self.reply(*health())
        db = connect()
        if where == '/status' or where.startswith('/api/'):
            try:
                return self.reply(*web.get(db, where, dict(urllib.parse.parse_qsl(url.query))))
            finally:
                db.close()
        self.reply(200, {
            'jobs': {f'{k} {p}': n for k, p, n in db.execute('select kind, prio, count(*) from jobs group by 1, 2')},
            'done': dict(db.execute('select action, count(*) from actions group by 1').fetchall())})
        db.close()

    def do_POST(self):
        where = urllib.parse.urlsplit(self.path).path.rstrip('/')
        origin = self.headers.get('Origin')
        if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get('Host'):  # Another website open in the browser
            return self.reply(403, {'error': 'not from this page'})
        if where == '/api/do':
            return self.button()
        player = where in ('/plex', '/emby', '/jellyfin')
        try:
            raw = self.rfile.read(min(int(self.headers.get('Content-Length', 0)), 10 << 20))  # Plex adds a picture
            event, video = players.read(where, self.headers.get('Content-Type', ''), raw)
            video = posixpath.normpath(video) if video else ''
            asked = json.loads(raw) if where == '/play' else {}
            extra, pairs = asked.get('languages') or [], asked.get('merged') or []
            if not isinstance(extra, list) or not isinstance(pairs, list) or not all(isinstance(x, str) for x in extra + pairs):
                raise ValueError('languages')
        except players.Busy as e:
            db = connect()
            add(db, e.key, 'find', NEW, 1 if e.event in players.PLAY else None)
            db.close()
            return self.reply(200, {'queued': f'Plex number {e.key}'})
        except OSError as e:
            log.warning('asking about a message to %s: %s', where, e)
            return self.reply(502, {'error': 'the media server did not answer'})
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            return self.reply(400, {'error': 'expected JSON with "file"'})
        if event not in players.PLAY | players.ADDED or (player and not video):
            return self.reply(200, {'ignored': event})
        if not known_place(video, where.strip('/')):
            return self.reply(200 if player else 400, {'ignored': event} if player else {'error': 'not a film or episode'})
        make, cannot = sort_requested(video, extra)
        merges, need, never = sort_pairs(video, pairs)
        make, cannot = make + [x for x in need if x not in make], cannot + never
        inside = inside_already(video, make) if make else set()
        db = connect()
        try:
            if where:
                request(db, video, event in players.PLAY, make, merges)
            else:  # subgen, when it wrote a file itself
                queue_new(db, video)
        finally:
            db.close()
        log.info('%s %s: %s%s', where or 'subgen', event, video, f' (asked for {extra + pairs}, making {make + merges})' if extra or pairs else '')
        self.reply(200, {'queued': video, **({'requested': [x for x in make if x not in inside] + merges, 'unsupported': cannot} if where == '/play' else {})})

    def button(self):
        if self.headers.get('X-MultiSub') != 'page':  # A form on another website can't send this
            return self.reply(403, {'error': 'not from this page'})
        db = connect()
        try:
            self.reply(*web.do(db, json.loads(self.rfile.read(min(int(self.headers.get('Content-Length', 0)), 1 << 16)))))
        except (ValueError, KeyError, TypeError, AttributeError):
            self.reply(400, {'error': 'that request made no sense'})
        finally:
            db.close()

    def log_message(self, *a):
        pass


web.app = sys.modules[__name__]  # Run as a script, so importing it there would make a second one


def forever(step, wait):
    db = connect()
    while True:
        try:
            if step(db):
                continue
        except Exception:
            log.exception(step.__name__)
        finally:
            doing.pop(threading.get_ident(), None)
        time.sleep(wait)


lanes = []


def health():
    """Is every thread there, and can the queue be read? Not about Ollama or subgen: a restart here wouldn't help those."""
    gone = [t.name for t in lanes if not t.is_alive()]
    try:
        db = sqlite3.connect(STATE, timeout=5)
        try:
            db.execute('select 1 from jobs limit 1').fetchone()
        finally:
            db.close()
    except sqlite3.Error as e:
        gone.append(f'queue: {e}')
    return (503, {'stopped': gone}) if gone else (200, {'ok': True})


def check_settings():
    """What is only read when it's needed, so that a mistake shows at once."""
    without = players.check()
    for name, url in ARRS.items():
        settings.path_map(name)
        if url and not settings.get(f'{name.upper()}_API_KEY'):
            ARRS[name] = ''
            without.append((name.title(), f'{name.upper()}_API_KEY'))
    for name, key in without:
        tell(name, f'{name} is not used, as it has an address but no key. Set {key}_FILE or {key}.')


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', stream=sys.stdout)
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))  # Docker's stop. Files are only put in place when they are finished
    check_settings()
    connect().close()
    check_languages()
    for step, wait in ((check_languages, 30), (pull_step, 15), (library_step, 3600), (fast_step, 5), (model_step, 10), (merge_step, 10), (duo_step, 30), (hear_step, 10),
                       (hear_new_step, 5), (refresh_step, 5), (clean_step, 30), (find_step, 5), (imports, 300)):
        lanes.append(threading.Thread(target=forever, args=(step, wait), name=step.__name__, daemon=True))
        lanes[-1].start()
    log.info('ready, old library %s, %d threads, working with %s', 'on' if BACKLOG else 'off', THREADS, ', '.join(
        [*(['subgen'] if SUBGEN else []), *(['Ollama'] if OLLAMA else []), *players.in_use(), *(k.title() for k, v in ARRS.items() if v)]) or 'nothing else')
    if not SUBGEN:
        log.warning('SUBGEN_URL is not set, so nothing is transcribed')
    if not OLLAMA:
        log.warning('OLLAMA_URL is not set, so only Chinese can be made, from English')
    ThreadingHTTPServer(('0.0.0.0', 8080), Handler).serve_forever()


if __name__ == '__main__':
    main()
