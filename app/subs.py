"""Subtitle names, text checks and merging. Nothing here talks to other services."""
import os
import re
from collections import Counter

VIDEO_EXT = {'.mkv', '.mp4', '.m4v', '.avi', '.mov', '.ts', '.webm', '.wmv', '.mpg'}
FLAGS = {'forced', 'sdh', 'cc', 'default'}

# Three letter codes (both kinds), as subgen writes them, to two letters
ISO3 = {
    'eng': 'en', 'jpn': 'ja', 'kor': 'ko', 'fre': 'fr', 'fra': 'fr', 'ger': 'de', 'deu': 'de', 'spa': 'es',
    'ita': 'it', 'por': 'pt', 'chi': 'zh', 'zho': 'zh', 'rus': 'ru', 'hin': 'hi', 'dut': 'nl', 'nld': 'nl',
    'swe': 'sv', 'nor': 'no', 'nob': 'no', 'nno': 'nn', 'dan': 'da', 'fin': 'fi', 'pol': 'pl', 'tur': 'tr',
    'tha': 'th', 'ara': 'ar', 'heb': 'he', 'cze': 'cs', 'ces': 'cs', 'hun': 'hu', 'gre': 'el', 'ell': 'el',
    'rum': 'ro', 'ron': 'ro', 'ukr': 'uk', 'vie': 'vi', 'ind': 'id', 'per': 'fa', 'fas': 'fa', 'tam': 'ta',
    'tel': 'te', 'mal': 'ml', 'kan': 'kn', 'mar': 'mr', 'ben': 'bn', 'urd': 'ur', 'tgl': 'tl', 'est': 'et',
    'lit': 'lt', 'lav': 'lv', 'ice': 'is', 'isl': 'is', 'wel': 'cy', 'cym': 'cy', 'lat': 'la', 'bul': 'bg',
    'srp': 'sr', 'hrv': 'hr', 'slo': 'sk', 'slk': 'sk', 'slv': 'sl', 'alb': 'sq', 'sqi': 'sq', 'cat': 'ca',
    'may': 'ms', 'msa': 'ms', 'geo': 'ka', 'kat': 'ka', 'mon': 'mn', 'gle': 'ga', 'baq': 'eu', 'eus': 'eu',
}
ISO2 = set(ISO3.values()) | {'gl', 'af', 'mk', 'bs', 'nb'}
CHINESE = {'zh', 'zh-hans', 'zh-cn', 'zh-sg', 'zh-hans-cn'}
TRADITIONAL = {'zh-hant', 'zh-tw', 'zh-hk', 'zh-hant-tw', 'zh-hant-hk'}


class Sub:
    """One subtitle file beside a video."""

    def __init__(self, path, tags):
        self.path = path
        self.flags = {t for t in tags if t in FLAGS}
        rest = [t for t in tags if t not in FLAGS and '+' not in t]  # 'en+zh' is a title
        self.number = next((t for t in rest if t.isdigit()), '')
        rest = [t for t in rest if not t.isdigit()]
        self.tag = '.'.join(rest)
        self.three = len(rest) == 1 and rest[0] in ISO3  # How subgen names its files
        # 'hi' is Hindi alone, but "hearing impaired" beside another language
        if len(rest) > 1 and 'hi' in rest:
            rest.remove('hi')
            self.flags.add('sdh')
        self.lang = language('-'.join(sorted(rest, key=len))) if rest else ''

    @property
    def forced(self):
        return 'forced' in self.flags

    def __repr__(self):
        return f'<{os.path.basename(self.path)} {self.lang} {sorted(self.flags)}>'


def language(tag):
    """The language of a tag: 'zh' for Simplified Chinese, 'xx-yy' for a merged pair, '' if unknown."""
    tag = tag.lower().replace('_', '-')
    if tag in CHINESE or tag in {'zh-hans', 'hans-zh'}:
        return 'zh'
    if tag in TRADITIONAL or tag == 'hant-zh':
        return 'zh-hant'
    if tag in {'pt-br', 'br-pt', 'pb', 'pt-pt'}:
        return 'pt'
    if tag in {'nb', 'nn'}:
        return 'no'
    if tag in ISO3:
        return ISO3[tag]
    if tag in ISO2:
        return tag
    parts = tag.split('-')
    if len(parts) == 2 and all(p in ISO2 for p in parts) and parts[0] != parts[1]:
        return tag
    return ''


def sidecars(video, names=None):
    """The .srt files that belong to a video, by the same rule as subgen and Plex."""
    folder, name = os.path.split(video)
    stem = os.path.splitext(name)[0]
    names = os.listdir(folder) if names is None else names
    found = []
    for n in names:
        base, ext = os.path.splitext(n)
        if ext.lower() == '.srt' and (base == stem or base.startswith(stem + '.')):
            found.append(Sub(os.path.join(folder, n), base[len(stem):].strip('.').lower().split('.') if base != stem else []))
    return sorted(found, key=lambda s: s.path)


def best(subs, lang):
    """The fullest subtitle in a language: plain ones first, then SDH. Never forced or numbered parts."""
    c = [s for s in subs if s.lang == lang and not s.forced and not s.number]
    return min(c, key=lambda s: (bool(s.flags), s.three, len(s.path), s.path), default=None)


def pair_name(a, b):
    """In the order asked for, the first on top: 'fr-en' and 'en-fr' are two different files."""
    return f'{a}-{b}'


def pair_path(video, a='en', b='zh'):
    """Where a merged subtitle goes. Plex reads the first part (English (ZH)), Emby shows the second as a title."""
    pair = pair_name(a, b)
    return f"{os.path.splitext(video)[0]}.{pair}.{pair.replace('-', '+')}.srt"


def file_code(lang):
    """The code for a file name. Alone, '.hi' could be taken for "hearing impaired", so Hindi keeps three letters."""
    return 'hin' if lang == 'hi' else lang


def short_name(path):
    """Where a three letter name (Film.chi.srt) belongs, or None if it is fine."""
    base, code = os.path.splitext(path[:-4]) if path.lower().endswith('.srt') else ('', '')
    lang = ISO3.get(code[1:].lower())
    return f'{base}.{lang}.srt' if lang and file_code(lang) == lang else None


def read_text(path):
    with open(path, 'rb') as f:
        raw = f.read()
    for enc in ('utf-8-sig', 'utf-16' if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else 'gb18030', 'latin-1'):
        try:
            return raw.decode(enc).replace('\r\n', '\n').replace('\r', '\n')
        except UnicodeDecodeError:
            continue


TIME = re.compile(r'(\d+):(\d\d):(\d\d)[,.](\d{1,3})\s*-->\s*(\d+):(\d\d):(\d\d)[,.](\d{1,3})')


def cues(text):
    """[(start ms, end ms, [lines])] from SRT text."""
    out, now = [], None
    lines = text.split('\n')
    for i, line in enumerate(lines):
        m = TIME.search(line)
        if m:
            if now and now[2] and now[2][-1].strip().isdigit():
                now[2].pop()  # The number of this cue, not text of the last one
            g = m.groups()
            t = [(int(g[k]) * 3600 + int(g[k + 1]) * 60 + int(g[k + 2])) * 1000 + int(g[k + 3].ljust(3, '0')) for k in (0, 4)]
            now = (t[0], t[1], [])
            out.append(now)
        elif now is not None and line.strip():
            now[2].append(line.strip())
    return [c for c in out if c[2]]


def stamp(ms):
    return f'{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}'


def to_srt(items):
    return ''.join(f'{n}\n{stamp(a)} --> {stamp(b)}\n' + '\n'.join(t) + '\n\n' for n, (a, b, t) in enumerate(items, 1))


MARKUP = re.compile(r'<[^>]+>|\{[^}]*\}')
HAN = re.compile('[\u3400-\u4dbf\u4e00-\u9fff]')
OTHER = re.compile('[\u3040-\u30ff\uac00-\ud7af\u0400-\u04ff\u0600-\u06ff\u0590-\u05ff\u0900-\u0dff\u0e00-\u0e7f\u0370-\u03ff]')
WORDS = re.compile(r"[A-Za-z][A-Za-z']*")
# None of these are common words in the other languages (unlike "no", "do", "in", "we" or "is")
COMMON = re.compile(r"\b(the|you|and|what|that|this|are|i'm|it's|don't|your|with|know|they|there|yeah|right)\b", re.I)


KANA = re.compile('[\u3040-\u30ff]')
COMMON_ZH = re.compile('[的了我你是不在有他她一这這个個们們吗嗎好么麼]')


def looks_chinese(items):
    """Share of cues with a very common Chinese character: over 0.4 in Chinese, 0 in anything else."""
    return sum(bool(COMMON_ZH.search(t)) and not KANA.search(t) for t in (' '.join(c[2]) for c in items)) / max(1, len(items))


def is_latin_line(s):
    s = MARKUP.sub('', s)
    return not HAN.search(s) and not OTHER.search(s) and bool(WORDS.search(s))


# "别碰我 Don't touch me.": Chinese, then a sentence of English on the same line
ONE_LINE = re.compile(r"^(.*[\u3400-\u9fff][^A-Za-z]*?)[\s-]+((?:[\"'(]*)[A-Za-z][^\u3400-\u9fff]*)$")


def chinese_part(line):
    """The line without an English sentence after the Chinese. Names (all capitalised, no full stop) stay."""
    m = ONE_LINE.match(MARKUP.sub('', line))
    if m and (any(w[0].islower() for w in WORDS.findall(m[2])) or m[2].rstrip()[-1] in '.!?'):
        return m[1].strip()
    return line


def split_dual(items):
    """The Chinese half of a Chinese + English subtitle, or None when it isn't one.

    Only counts whole lines: names or single English words inside a Chinese line don't make it dual."""
    both, chinese = 0, []
    for a, b, lines in items:
        # Some files hold both languages on one line: "你好 Hello there"
        parts = []
        for line in lines:
            bits = re.split(r'\\N', line)
            parts += [x for x in bits if x.strip()]
        raw = [x for x in parts if HAN.search(MARKUP.sub('', x))]
        zh = [chinese_part(x) for x in raw]
        if zh and (zh != raw or any(is_latin_line(x) for x in parts)):
            both += 1
        if zh:
            chinese.append((a, b, zh))
    if len(items) < 10 or both < len(items) * 0.5:
        return None
    return chinese


def looks_english(items):
    """Share of cues with common English words: about half in English, next to none in other languages."""
    if not items:
        return 0.0
    text = [MARKUP.sub('', ' '.join(t)) for _, _, t in items]
    if sum(bool(HAN.search(t) or OTHER.search(t)) for t in text) > len(text) * 0.2:
        return 0.0
    return sum(bool(COMMON.search(t)) for t in text) / len(text)


def same_timing(a, b):
    """True when one was translated from the other: the same cues at the same times."""
    if not a or abs(len(a) - len(b)) > max(2, len(a) * 0.02):
        return False
    times = Counter((x, y) for x, y, _ in b)
    hit = sum(min(1, times[(x, y)]) for x, y, _ in a)
    return hit >= len(a) * 0.97


def merge_same(top, bottom):
    """Join two subtitles with the same timing, line for line."""
    low = {}
    for a, b, t in bottom:
        low.setdefault((a, b), []).extend(t)
    out = [(a, b, [' '.join(t)] + ([' '.join(low.pop((a, b)))] if (a, b) in low else [])) for a, b, t in top]
    out += [(a, b, t) for (a, b), t in low.items()]
    return sorted(out, key=lambda c: (c[0], c[1]))


def merge_by_time(top, bottom, need=0.5):
    """Join two subtitles timed to the same video: lines go together when they overlap by half of the shorter.

    Returns the cues and the share of lines that found a partner in a small group. A low share means
    another cut or an offset, where the text has to be compared instead."""
    a, b = (sorted(x, key=lambda c: c[:2]) for x in (top, bottom))
    if not a or not b:
        return [], 0.0
    parent = list(range(len(a) + len(b)))

    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    first = 0
    for i, (start, end, _) in enumerate(a):
        while first < len(b) and b[first][0] < start - 30000:
            first += 1
        j = first
        while j < len(b) and b[j][0] < end:
            shared = min(end, b[j][1]) - max(start, b[j][0])
            if shared > 0 and shared >= need * max(1, min(end - start, b[j][1] - b[j][0])):
                parent[root(len(a) + j)] = root(i)
            j += 1
    groups = {}
    for n, c in enumerate(a + b):
        groups.setdefault(root(n), ([], []))[n >= len(a)].append(c)
    out, good = [], 0
    for x, y in groups.values():
        lead = x or y  # The top language sets the timing
        out.append((lead[0][0], max(c[1] for c in lead), [' '.join(' '.join(c[2]) for c in part) for part in (x, y) if part]))
        if x and y and len(x) <= 3 and len(y) <= 3:
            good += len(x) + len(y)
    return sorted(out, key=lambda c: c[:2]), good / len(parent)


def verdict(sub_time, video_time, added, listed, leeway=3600):
    """What to do with a subtitle by its dates: keep, touch or stale.

    added:  when Radarr / Sonarr imported the video, None if they don't know it
    listed: the subtitle was imported together with this video"""
    if sub_time >= video_time - leeway:
        return 'keep'
    if added is None:
        return 'unknown'
    if sub_time >= added - leeway or listed:
        return 'touch'
    return 'stale'
