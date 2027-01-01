"""Reads the messages Plex, Emby and Jellyfin send, and asks them to look at one video again."""
import json
import ssl
import urllib.parse
import urllib.request
from email.parser import BytesParser
from email.policy import HTTP

import settings

PLEX, EMBY, JELLYFIN = (settings.url(f'{x}_URL') for x in ('PLEX', 'EMBY', 'JELLYFIN'))  # Only the ones that are set are used
PLEX_VERIFY = settings.yes('PLEX_VERIFY', True)  # Off for an address that Plex's certificate isn't for
PLAY = {'media.play', 'playback.start', 'PlaybackStart', 'play'}
ADDED = {'library.new', 'ItemAdded', 'added'}


class Busy(Exception):
    """Plex didn't say which file it meant."""
    def __init__(self, event, key):
        super().__init__(key)
        self.event, self.key = event, str(int(key))


def token(name):
    return settings.get(f'{name.upper()}_TOKEN')


def in_use():
    return [name for name, url in (('Plex', PLEX), ('Emby', EMBY), ('Jellyfin', JELLYFIN)) if url]


def check():
    """Stop using the ones without a key, and return which those are."""
    settings.path_map()
    without = []
    for name in in_use():
        settings.path_map(name)
        if not token(name):
            globals()[name.upper()] = ''
            without.append((name, f'{name.upper()}_TOKEN'))
    return without


def ask(url, headers, body=None):
    ctx = ssl._create_unverified_context() if PLEX and not PLEX_VERIFY and url.startswith(f'{PLEX}/') else None
    r = urllib.request.Request(url, None if body is None else json.dumps(body).encode(),
                               {'Accept': 'application/json', 'Content-Type': 'application/json', **headers})
    with urllib.request.urlopen(r, timeout=30, context=ctx) as f:
        got = f.read()
    return json.loads(got) if got.strip()[:1] in (b'{', b'[') else None


def fields(kind, raw):
    """The fields of a form, or the JSON body itself."""
    if kind.startswith('multipart/'):
        m = BytesParser(policy=HTTP).parsebytes(b'Content-Type: ' + kind.encode() + b'\r\n\r\n' + raw)
        return {p.get_param('name', header='content-disposition'): p.get_payload(decode=True).decode('utf-8', 'replace')
                for p in m.iter_parts() if p.get_filename() is None}
    if kind.startswith('application/x-www-form-urlencoded'):
        return dict(urllib.parse.parse_qsl(raw.decode()))
    return json.loads(raw)


def plex_file(key):
    if not PLEX:
        return None
    item = ask(f'{PLEX}/library/metadata/{int(key)}', {'X-Plex-Token': token('plex')})['MediaContainer']['Metadata'][0]
    path = next((p['file'] for m in item.get('Media', []) for p in m['Part'] if p.get('file')), None)
    return path and settings.ours(path, 'plex')


def jellyfin_key():
    return {'Authorization': f'MediaBrowser Token="{token("jellyfin")}"'}


def jellyfin_file(item):
    if not JELLYFIN:
        return None
    q = urllib.parse.urlencode({'ids': item, 'fields': 'Path'})
    got = ask(f'{JELLYFIN}/Items?{q}', jellyfin_key())['Items']
    return settings.ours(got[0]['Path'], 'jellyfin') if got and got[0].get('Path') else None


def read(where, kind, raw):
    """(event, path) of a message, or (event, None) when it isn't about a video we can find."""
    got = fields(kind, raw)
    if where == '/plex':
        got = json.loads(got['payload'])
        event = got['event']
        wanted = event in PLAY | ADDED and got.get('Metadata', {}).get('type') in ('movie', 'episode')
        try:
            return event, plex_file(got['Metadata']['ratingKey']) if wanted else None
        except OSError as e:
            raise Busy(event, got['Metadata']['ratingKey']) from e
    if where == '/emby':
        got = json.loads(got['data']) if 'data' in got else got
        return got['Event'], settings.ours((got.get('Item') or {}).get('Path') or '', 'emby')
    if where == '/jellyfin':
        event = got['NotificationType']
        return event, jellyfin_file(got['ItemId']) if event in PLAY | ADDED else None
    source = str(got.get('source', '')).lower()  # MultiSub's own plugin says which player it is in
    return got.get('event', 'added'), settings.ours(got['file'], source if source in ('plex', 'emby', 'jellyfin') else '')


def refresh_plex(video):
    """Only the folder of this video."""
    folder, h = settings.theirs(video, 'plex').replace('\\', '/').rpartition('/')[0], {'X-Plex-Token': token('plex')}
    for s in ask(f'{PLEX}/library/sections', h)['MediaContainer']['Directory']:
        for place in s['Location']:
            if f'{folder}/'.startswith(place['path'].replace('\\', '/').rstrip('/') + '/'):
                whole = folder.replace('/', '\\') if '\\' in place['path'] else folder
                ask(f"{PLEX}/library/sections/{s['key']}/refresh?" + urllib.parse.urlencode({'path': whole}), h)
                break


def refresh_emby(video):
    """Only this video."""
    path, h = settings.theirs(video, 'emby'), {'X-Emby-Token': token('emby')}
    items = ask(f'{EMBY}/emby/Items?' + urllib.parse.urlencode({'Recursive': 'true', 'Path': path}), h)['Items']
    for i in items:  # At once. Emby waits a minute and a half after the message below, which is for videos it doesn't have yet
        ask(f"{EMBY}/emby/Items/{i['Id']}/Refresh?MetadataRefreshMode=Default&ImageRefreshMode=Default", h, {})
    if not items:
        ask(f'{EMBY}/emby/Library/Media/Updated', h, {'Updates': [{'Path': path, 'UpdateType': 'Modified'}]})


def refresh_jellyfin(video):
    ask(f'{JELLYFIN}/Library/Media/Updated', jellyfin_key(), {'Updates': [{'Path': settings.theirs(video, 'jellyfin'), 'UpdateType': 'Modified'}]})


def refresh(video):
    """Have every player that is in use look at it again. One that fails doesn't stop the others."""
    wrong = []
    for name, url, step in (('Plex', PLEX, refresh_plex), ('Emby', EMBY, refresh_emby), ('Jellyfin', JELLYFIN, refresh_jellyfin)):
        if url:
            try:
                step(video)
            except Exception as e:
                wrong.append(f'{name}: {e}')
    if wrong:
        raise OSError(', '.join(wrong))
