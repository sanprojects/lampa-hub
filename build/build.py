#!/usr/bin/env python3
"""Aggregate Lampa plugin stores into dist/catalog.json and bake it into dist/lampa-hub.js.

Sources (all merged, de-duplicated by normalised URL):
  lampaplugins   JSON store           https://lampaplugins.github.io/store/extensions.json
  k03mad         JSON store           https://k03mad.github.io/lampa/store.json
  skaztv         JSON store           https://skaztv.online/extensions.json (Wayback snapshot when unreachable)
  bylampa        in-code list         https://bylampa.github.io/addon.js
  lampaguide     HTML catalogue       https://lampaguide.com/plugins
  github         repo search          topic:lampa-plugin / lampa-plugins / lampa (+ jsDelivr file listing)

Every unique URL is then probed (alive, size, Last-Modified, version / name / description
parsed from the script header). Run:  python3 build/build.py [--no-github] [--no-probe] [--full] [--cache PATH]

Builds are incremental: dist/probe-cache.json (published next to catalog.json) keeps per-URL validators and every value
derived from a body, so unchanged plugins (HTTP 304 / same body hash) are neither downloaded nor analysed again.
"""
import argparse, base64, concurrent.futures as cf, copy, datetime as dt, email.utils, gzip, hashlib, html, ipaddress, json, os, re, subprocess, sys, time, zlib
import urllib.request, urllib.parse, urllib.error
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA = 'Mozilla/5.0 (lampa-hub build)'
_NOW = dt.datetime.now(dt.timezone.utc)
NOW = _NOW.strftime('%Y-%m-%d')
NOW_TS = _NOW.strftime('%Y-%m-%dT%H:%M:%SZ')  # catalog 'generated_at': the client needs hours to judge the seed's age

STORES = [
    ('lampaplugins', 'https://lampaplugins.github.io/store/extensions.json', 'json'),
    ('k03mad', 'https://k03mad.github.io/lampa/store.json', 'json'),
    ('skaztv', 'https://skaztv.online/extensions.json', 'json'),
    ('bylampa', 'https://bylampa.github.io/addon.js', 'bylampa'),
    ('lampaguide', 'https://lampaguide.com/plugins', 'lampaguide'),
]
WAYBACK = {'skaztv'}  # live host is unreachable from some networks: fall back to the newest Wayback snapshot
PRIORITY = ['lampaplugins', 'skaztv', 'k03mad', 'bylampa', 'lampaguide', 'github']


def get(url, timeout=20, limit=None, headers=None):
    req = urllib.request.Request(url, headers=dict({'User-Agent': UA, 'Accept-Encoding': 'gzip'}, **(headers or {})))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit) if limit else r.read()
        if r.headers.get('Content-Encoding') == 'gzip' or data[:2] == b'\x1f\x8b':
            try:
                data = gzip.decompress(data)
            except Exception:
                pass
        return r.status, r.headers, data


# ---------------------------------------------------------------- normalisation
GROUPS = {'онлайн видео': 'Онлайн', 'онлайн': 'Онлайн', 'телевидение': 'ТВ', 'управление': 'Управление',
          'разное': 'Разное', 'мои': 'Разное', 'сообщество': 'Разное', 'интерфейс': 'Интерфейс', 'торренты': 'Торренты',
          'тв': 'ТВ', 'радио': 'Радио', 'музыка': 'Музыка', '18+': '18+', 'tmdb proxy': 'TMDB Proxy'}


def norm_group(g):
    if not g:
        return None
    g = g.strip()
    if g.startswith('@') or g.lower() == 'популярные':
        return None
    return GROUPS.get(g.lower(), g)


# characters JS String.prototype.trim() removes (WhiteSpace + LineTerminator); Python's strip() set differs
JS_WS = '\t\n\v\f\r                  　﻿'
KEY_URL_RE = re.compile(r'(?:[a-z]+:)?//([^/?#]+)([^?#]*)(?:\?([^#]*))?', re.I | re.A)
KEY_DROP_RE = re.compile(r'(v|ver|version|t|_|cache|rnd|reset|logged|origin|email)=', re.I | re.A)


def key(url):
    """Literal port of keyOf() in plugin/lampa-hub.src.js (the reference): both must give the same id for any url,
    since the client restores omitted ids with keyOf(url). build/tests/test_key.py checks it against node."""
    u = url.strip(JS_WS).replace('cub.watch', 'cub.red', 1).replace('bwa.to', 'bwa.ad', 1)
    m = KEY_URL_RE.match(u)
    if not m:
        return u.lower()
    host = m.group(1).lower()
    host = host[4:] if host.startswith('www.') else host
    q = '&'.join(kv for kv in (m.group(3) or '').split('&') if kv and not KEY_DROP_RE.match(kv))
    return host + m.group(2).rstrip('/') + ('?' + q if q else '')


def valid_url(u):
    return bool(re.match(r'^https?://[^\s<>]+$', u.strip()))


# ---------------------------------------------------------------- collectors
def from_json(name, text):
    out = []
    for g in json.loads(text).get('results', []):
        for r in g.get('results', []):
            out.append(dict(url=r.get('link'), name=r.get('name'), source=name, descr=r.get('descr'), author=r.get('author'),
                            version=r.get('version'), group=norm_group(g.get('title')), popular=(g.get('hpu') == 'best') or None))
    return out


def from_bylampa(name, text):
    cat = {'interface': 'Интерфейс', 'management': 'Управление', 'music': 'Музыка', 'online': 'Онлайн', 'radio': 'Радио',
           'sisi': '18+', 'tmdb_proxy': 'TMDB Proxy', 'tv': 'ТВ', 'torrent': 'Торренты'}
    out = []
    for b in re.split(r'Lampa\.SettingsApi\.addParam\(', text):
        m = re.search(r"itemON\(\s*['\"]([^'\"]+)['\"]\s*,\s*['\"]([^'\"]*)['\"]\s*,\s*['\"]([^'\"]*)['\"]", b)
        if not m:
            continue
        c = re.search(r"component:\s*['\"]add_(\w+?)_plugin['\"]", b)
        d = re.search(r"field:\s*\{[^}]*?description:\s*'((?:[^'\\]|\\.)*)'", b, re.S)
        out.append(dict(url=m.group(1), name=m.group(2), source=name, author=m.group(3),
                        descr=d.group(1).replace("\\'", "'") if d else None, group=cat.get(c.group(1)) if c else None))
    return out


class Guide(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sec, self.cur, self.field, self.out = None, None, None, []

    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == 'section' and (a.get('id') or '').endswith('-plugins'):
            self.sec = a['id'][:-8]
        elif tag == 'div' and 'plugin-card' in (a.get('class') or '').split():
            self.cur = {'sec': self.sec, 'name': '', 'descr': '', 'url': '', 'status': None, 'page': None}
        elif self.cur is not None:
            if tag == 'a' and (a.get('href') or '').startswith('/plugins/'):
                self.cur['page'] = 'https://lampaguide.com' + a['href']
                self.field = 'name'
            elif tag == 'p':
                self.field = 'descr'
            elif tag == 'code':
                self.field = 'url'
            elif tag == 'span' and 'plugin-status' in (a.get('class') or ''):
                self.cur['status'] = (a['class'].split()[-1])

    def handle_endtag(self, tag):
        if tag in ('a', 'p', 'code'):
            self.field = None
        elif tag == 'section':
            self.sec = None
        if tag == 'div' and self.cur and self.cur['url'] and self.cur['name']:
            self.out.append(self.cur)
            self.cur = None

    def handle_data(self, data):
        if self.cur is not None and self.field:
            self.cur[self.field] += data


def from_lampaguide(name, text):
    sec = {'online': 'Онлайн', 'torrent': 'Торренты', 'tv': 'ТВ', 'interface': 'Интерфейс', 'tools': 'Инструменты',
           'integration': 'Интеграции', 'mediaserver': 'Медиасерверы', 'stores': 'Магазины', 'radio': 'Радио',
           'adult': '18+', 'special': 'Специальные', 'system': 'Системные'}
    p = Guide()
    p.feed(text)
    out = []
    for c in p.out:
        url = c['url'].strip()
        if not valid_url(url):
            continue  # "torr.to/<ключ>" style templates
        nm = re.sub(r'^[^\w\[(]+', '', c['name']).strip()
        ds = re.sub(r'\s*Плагин для Lampa: адрес для установки, статус и пошаговая инструкция\.?', '', c['descr']).strip()
        out.append(dict(url=url, name=nm, source=name, descr=ds or None, group=sec.get(c['sec']), status=c['status'], page=c['page']))
    return out


def collect():
    raw, report = [], []
    for name, url, kind in STORES:
        text, via = None, url
        try:
            text = get(url, 40)[2].decode('utf-8', 'replace')
        except Exception as e:
            if name in WAYBACK:
                try:
                    cdx = json.loads(get('http://archive.org/wayback/available?url=' + urllib.parse.quote(url.split('//')[1]), 30)[2])
                    ts = cdx['archived_snapshots']['closest']['timestamp']
                    via = 'http://web.archive.org/web/%sid_/%s' % (ts, url)
                    text = get(via, 60)[2].decode('utf-8', 'replace')
                    via += ' (wayback)'
                except Exception as e2:
                    report.append((name, 0, 'unreachable: %s / wayback: %s' % (e, e2)))
                    continue
            else:
                report.append((name, 0, 'unreachable: %s' % e))
                continue
        try:
            recs = {'json': from_json, 'bylampa': from_bylampa, 'lampaguide': from_lampaguide}[kind](name, text)
        except Exception as e:
            report.append((name, 0, 'parse error: %s' % e))
            continue
        report.append((name, len(recs), via))
        raw += recs
    return raw, report


# ---------------------------------------------------------------- merge
def merge(raw):
    byk = {}
    for r in raw:
        if not r.get('url') or not valid_url(r['url']):
            continue
        k = key(r['url'])
        e = byk.setdefault(k, dict(id=k, urls=[], names=[], descrs=[], authors=[], versions=[], groups=[], sources=[], pages=[], flags={}))
        if r['url'].strip() not in e['urls']:
            e['urls'].append(r['url'].strip())
        for f, dst in (('name', 'names'), ('descr', 'descrs'), ('author', 'authors'), ('version', 'versions'), ('group', 'groups'), ('page', 'pages')):
            v = (r.get(f) or '').strip() if isinstance(r.get(f), str) else r.get(f)
            if v:
                e[dst].append((PRIORITY.index(r['source']), v))
        if r['source'] not in e['sources']:
            e['sources'].append(r['source'])
        for f in ('popular', 'status', 'repo', 'stars', 'pushed', 'created', 'topics', 'found', 'license', 'homepage', 'archived'):
            if r.get(f) is not None:
                e['flags'][f] = r[f]
    out = []
    for e in byk.values():
        best = lambda lst, longest=False: (sorted(lst, key=lambda t: (-len(t[1]) if longest else t[0]))[0][1] if lst else None)
        https_first = sorted(e['urls'], key=lambda u: (not u.startswith('https'), len(u)))
        names = sorted(e['names'], key=lambda t: t[0])
        p = dict(id=e['id'], name=names[0][1] if names else os.path.basename(e['id']),
                 url=https_first[0], mirrors=sorted(https_first[1:]) or None,
                 author=best(e['authors']), descr=best(e['descrs'], True), version=best(e['versions']),
                 group=best(e['groups']) or 'Разное', sources=sorted(e['sources'], key=PRIORITY.index),
                 alt_names=sorted({n for _, n in e['names'] if n != names[0][1]}) or None, page=best(e['pages']))
        p.update(e['flags'])
        out.append({k: v for k, v in p.items() if v not in (None, [], '')})
    return out


# ---------------------------------------------------------------- copies of one plugin
# Version / test copies of one file in one repo folder: foo_v2.js, foo-1.3.js, foo (1).js, foo.old.js, foo-test.js.
VER_TAIL = re.compile(r'(?:[._ -]*v(?:er)?\.?\d+(?:\.\d+)*[a-z]?|[._ -]+\d+(?:\.\d+)+|[._ -]*\(\d+\)|'
                      r'[._ -]+(?:copy|old|new|beta|alpha|test|dev|backup|bak|orig))+$', re.I)
NUM_TAIL = re.compile(r'[._ -]?\d+$')  # foo2.js: a version only when foo.js itself is in the same folder (t1/t2/t3 are not)
COPY_MARK = re.compile(r'[._ -](?:copy|old|beta|alpha|test|dev|backup|bak|orig)\b|\(\d+\)', re.I)


def file_series(path):
    """(stripped base name, needed NUM_TAIL) of a plugin file name: title_compat_v10.js -> ('title_compat', False)."""
    b = os.path.splitext(os.path.basename(urllib.parse.unquote(path)))[0]
    s = VER_TAIL.sub('', b) or b
    if NUM_TAIL.search(s) and len(NUM_TAIL.sub('', s)) >= 3 and not re.search(r'(?<!\d)18$', s):  # vkvideo18: the adult variant
        return (VER_TAIL.sub('', NUM_TAIL.sub('', s)) or s).lower(), True
    return s.lower(), False


def fold_into(dst, src):
    dst['mirrors'] = sorted({u for u in (dst.get('mirrors') or []) + [src['url']] + (src.get('mirrors') or []) if u != dst['url']})


def fold_copies(plugins):
    """Fold GitHub-found copies into one entry (their urls go to its mirrors, sorted); store-listed entries are never folded.

    1. Store copies: a found file whose body (whitespace ignored) equals a store-listed plugin's body.
    2. Version series: found files of one repo folder whose names differ only by a version / copy suffix (VER_TAIL;
       a bare number only next to the unnumbered file; stripped names under 3 chars or GENERIC are left alone).
       The survivor: alive, then store-listed, then not a test/old/copy file, then the highest version, then the newest.
    Returns (store copies folded, series, version copies folded)."""
    drop = set()
    store = {}
    for p in plugins:
        nb = dv(p, 'nb') if p['sources'] != ['github'] and has_body(p) else None
        if nb:  # None: the body could not be downloaded again, never a match key
            store.setdefault(nb, p)
    nstore = 0
    for p in plugins:
        nb = dv(p, 'nb') if p['sources'] == ['github'] and store and has_body(p) else None
        if nb:
            t = store.get(nb)
            if t:
                fold_into(t, p)
                drop.add(id(p))
                nstore += 1
    groups = {}
    for p in plugins:
        sig = None if id(p) in drop else file_sig(p)
        if sig and sig[1].endswith('.js'):
            base, numbered = file_series(sig[1])
            if len(base) >= 3 and base not in GENERIC:
                groups.setdefault((sig[0], os.path.dirname(sig[1]), base), []).append((p, numbered))
    nser = nver = 0
    for g in groups.values():
        if not any(not numbered for _, numbered in g):
            g = []  # only foo2 / foo3 without foo: separate plugins, not versions
        g = [p for p, _ in g]
        if len(g) < 2 or sum(1 for p in g if p['sources'] == ['github']) < 1:
            continue

        def rank(p):
            b = os.path.splitext(os.path.basename(urllib.parse.unquote(urllib.parse.urlsplit(p['url']).path)))[0]
            ver = tuple(int(x) for x in re.findall(r'\d+', b[len(file_series(b + '.js')[0]):]))
            return ((p.get('probe') or {}).get('http', 200) == 200, p['sources'] != ['github'], not COPY_MARK.search(b), ver,
                    p.get('updated') or p.get('pushed') or '', -len(p['url']))
        g.sort(key=rank, reverse=True)
        folded = [p for p in g[1:] if p['sources'] == ['github']]
        if folded:
            nser += 1
            for p in folded:
                fold_into(g[0], p)
                drop.add(id(p))
                nver += 1
    plugins[:] = [p for p in plugins if id(p) not in drop]
    return nstore, nser, nver


# ---------------------------------------------------------------- screenshots
SCREENS_URL = ['https://tv-ch.ru/%s/' % s for s in ('lampa-interface', 'lampa-plugins-for-control', 'lampa-plugins-for-online-viewing',
                                                    'lampa-plugins-for-torrent-viewing', 'radio-plugins-for-lampa', 'smena-servera-lampa')]


def pick_img(tag):
    """Largest srcset candidate up to 800px wide, else src."""
    src = re.search(r'\ssrc="([^"]+)"', tag)
    best = src.group(1) if src else None
    ss = re.search(r'srcset="([^"]+)"', tag)
    if ss:
        cands = []
        for part in ss.group(1).split(','):
            bits = part.split()
            if len(bits) == 2 and bits[1].endswith('w') and bits[1][:-1].isdigit() and int(bits[1][:-1]) <= 800:
                cands.append((int(bits[1][:-1]), bits[0]))
        if cands:
            best = max(cands)[1]
    return best if best and best.startswith('https://') and best.isascii() else None


def fetch_screens():
    """plugin key -> screenshot URL from the tv-ch.ru articles (the first page that shows a plugin wins)."""
    out = {}
    for url in SCREENS_URL:
        try:
            text = get(url, timeout=30)[2].decode('utf-8', 'replace')
        except Exception as e:
            print('screens: unavailable', url, e)
            continue
        for k, v in parse_screens(text).items():
            out.setdefault(k, v)
    return out


def parse_screens(text):
    """plugin key -> screenshot URL, parsed from one tv-ch.ru article (heading, image(s), plugin .js links)."""
    start = text.find('wp-block-heading')
    ends = [i for i in (text.find('id="comments"', start), text.find('Комментарии</span>', start), text.find('<footer', start)) if i > 0]
    end = min(ends) if ends else -1
    body = text[start:end if end > 0 else None]
    out, img, urls = {}, None, []

    def flush():
        if img:
            for u in urls:
                out.setdefault(key(u), img)

    for m in re.finditer(r'<h[23][^>]*>|<img\b[^>]*>|href="(https?://[^"]+\.js)(?:\?[^"]*)?"', body):
        t = m.group(0)
        if t.startswith('<h'):
            flush()
            img, urls = None, []
        elif t.startswith('<img'):
            img = img or pick_img(t)
        elif 'tv-ch.ru' not in m.group(1):
            urls.append(m.group(1))
    flush()
    return out


def apply_screens(plugins, screens):
    n = 0
    for p in plugins:
        if not p.get('img') and p['id'] in screens:
            p['img'] = screens[p['id']]
            n += 1
    return n


# ---------------------------------------------------------------- probing
RE_VER = [re.compile(p, re.I) for p in (
    r"@version\s+v?([\w.\-+]+)", r"\bversion['\"]?\s*[:=]\s*['\"]v?(\d[\w.\-+]*)['\"]",
    r"\bplugin_version\s*=\s*['\"]v?(\d[\w.\-+]*)['\"]", r"\bVERSION\s*=\s*['\"]v?(\d[\w.\-+]*)['\"]",
    r"//\s*v(?:ersion)?[:\s]\s*v?(\d+\.\d+[\w.\-+]*)")]


BODIES = {}  # plugin id -> script text downloaded by this build (never written to the catalog); see DERIVED for cached ones
PROBE_LIMIT = 1_000_000


def sig_hash(text):
    """Catalog sig.h: FNV-1a 32-bit over the UTF-8 bytes of the script with '\\r' removed and JS-trim()med.
    The client hashes the body it fetched the same way to tell that the code changed after the build checked it."""
    h = 0x811c9dc5
    for b in text.replace('\r', '').strip(JS_WS).encode('utf-8'):
        h = ((h ^ b) * 0x01000193) & 0xffffffff
    return '%08x' % h


def body_sig(body):
    """sig_hash of a fetched body, or None when the client could not reproduce it (cut at PROBE_LIMIT / not UTF-8)."""
    if len(body) >= PROBE_LIMIT:
        return None
    try:
        return sig_hash(body.decode('utf-8'))
    except UnicodeDecodeError:
        return None


def probe(p):
    """GET the plugin URL (conditional on the previous build's validators, see cget) -> probe info.
    A 304 or a 200 with the same body hash reuses the cached info and derived values (DERIVED); BODIES then holds
    nothing (304) or the body (200). info['_how']: 'fresh' | 'cached' | 'failed', counted by probe_all()."""
    u = p['url']
    info = {'checked': NOW}
    try:
        hit, old = _HITS.get(u), cache_prev(u)
        if hit and (hit[0] != 304 or (old and 'i' in old)):
            st, h, body, old = hit  # downloaded (or 304-checked) by github_discover() moments ago
        else:
            st, h, body, old = cget(u, PROBE_LIMIT, 'i')
        if st == 304:
            info.update(old['i'])
            DERIVED[p['id']] = dict(old.get('d') or {})
            ent = validators(h, old)
            info['_how'] = 'cached'
        else:
            info['http'] = st
            info['size'] = int(h.get('Content-Length') or len(body))
            lm = h.get('Last-Modified')
            if lm:
                info['updated'] = email.utils.parsedate_to_datetime(lm).strftime('%Y-%m-%d')
            full = body.decode('utf-8', 'replace')
            txt = full[:120_000]
            BODIES[p['id']] = full
            if st == 200:
                info['sig'] = body_sig(body)
            info['lampa'] = bool(re.search(r'\bLampa\b|Lampa\.', txt))
            for rx in RE_VER:
                m = rx.search(txt)
                if m:
                    info['ver_parsed'] = m.group(1)
                    break
            m = re.search(r"@description\s+(.+)", txt) or re.search(r"\bdescription['\"]?\s*:\s*['\"]([^'\"\n]{8,200})['\"]", txt)
            if m:
                info['descr_parsed'] = m.group(1).strip()
            m = re.search(r"@(?:author|autor)\s+(.+)", txt)
            if m:
                info['author_parsed'] = m.group(1).strip()
            hb = body_hash(body)
            same = bool(old and 'i' in old and old.get('h') == hb)
            DERIVED[p['id']] = dict(old.get('d') or {}, _b=full) if same else {'_b': full, 'ok': bool(full)}
            ent = validators(h, {'h': hb, 'f': old['f'] if same else NOW, 'i': dict(info)})
            ent['i'].pop('checked')
            if (CACHE_NEW.get(u) or {}).get('g'):
                ent['g'] = CACHE_NEW[u]['g']  # github_discover()'s verdict on the same body
            info['_how'] = 'cached' if same else 'fresh'
        CACHE_NEW[u] = ent
        PROBED[p['id']] = u
    except urllib.error.HTTPError as e:
        info['http'] = e.code
        info['_how'] = 'failed'
    except Exception as e:
        info['http'] = 0
        info['err'] = type(e).__name__
        info['_how'] = 'failed'
    if info['_how'] == 'failed' and u in CACHE_PREV:
        CACHE_NEW.setdefault(u, CACHE_PREV[u])  # a transient failure must not cost the next build its cache entry
    return info


def probe_all(plugins):
    with cf.ThreadPoolExecutor(24) as ex:
        for p, info in zip(plugins, ex.map(probe, plugins)):
            how = info.pop('_how')
            PROBE_STATS[how] += 1
            sig = info.pop('sig', None)
            if sig:
                p['sig'] = {'h': sig}
            p['probe'] = info
            if info.get('http') == 200:
                p.setdefault('updated', info.get('updated'))
                if not p.get('version') and info.get('ver_parsed'):
                    p['version'] = info['ver_parsed']
                if not p.get('author') and info.get('author_parsed'):
                    p['author'] = info['author_parsed']
            if p.get('updated') is None:
                p.pop('updated', None)
    print('probe: %(fresh)d fresh, %(cached)d cached (304/same), %(failed)d failed' % PROBE_STATS)


# ---------------------------------------------------------------- incremental builds: dist/probe-cache.json
# Published on Pages next to catalog.json and loaded when the next build starts (--cache PATH|URL overrides, --full skips it).
# probes: url -> {e: ETag, lm: Last-Modified, h: body hash, f: date of the last full download, i: probe info,
#                 d: values derived from the body (DERIVE), g: github_discover() verdict [Lampa plugin?, norm_body hash]}
# pairs:  twin Jaccard by body pair;  gh: GitHub API path -> {e: ETag, d: the response as gh_slim() keeps it}.
# A plugin whose server answers 304 (or 200 with the same body hash) is neither downloaded nor analysed again. Each entry
# is downloaded in full again after STALE_DAYS plus a stable per-URL jitter (so they do not all expire in one build).
# The cached values were made by the rules of this very build.py: when it changes (logic_key) only the GitHub part is kept,
# and that only while gh_slim() and its key lists stay the same (gh_v = gh_schema_key()).
CACHE_V = 1
STALE_DAYS = 7
CACHE_PREV, CACHE_NEW = {}, {}  # url -> entry: previous build's / this build's
GH_PREV, GH_NEW = {}, {}        # GitHub API path -> {'e': ETag, 'd': slimmed JSON}
PAIRS_PREV, PAIRS_NEW = {}, {}  # ai_key(recipient) + ai_key(donor) -> Jaccard of their shingles
SRCH_PREV, SRCH_NEW = {}, {}    # code search page 'query|page' -> {'t': unix time, 'n': total_count, 'h': [[full_name, fork, path]]}
SEARCH_TTL_DAYS = 14            # a cached code search page younger than this is "fresh" (the stalest pages are fetched first)
SEARCH_STALE_DAYS = 60          # ... and an older one still stands in for a page this build could not fetch, up to this age: the Actions
                                # token is rate limited (HTTP 429) before the first page, so without it the catalog would only shrink
SEARCH_SEED = os.path.join(ROOT, 'build', 'search-seed.json.gz')  # search pages of a full run with a personal token (build/search_seed.py)
_HITS = {}    # url -> (status, headers, body | None, previous entry) fetched by github_discover(), reused by probe()
PROBED = {}   # plugin id -> url its probe (and its cache entry) used
DERIVED = {}  # plugin id -> values derived from its body: memo of DERIVE, from the cache when the body was not downloaded
PROBE_STATS = {'fresh': 0, 'cached': 0, 'failed': 0, 'refetched': 0, 'refetch_failed': 0}
GH_STATS = {'304': 0, '200': 0}
CACHE_SIZE = {}  # cache_bytes / cache_gzip_bytes of the dist/probe-cache.json this build wrote
CACHE_LOAD = {'status': 'none'}  # what load_cache() did: status ok | logic | missing | corrupt | full, src, generated_at
REFETCH_TRIES = 3  # attempts to download a body again (refetch) before the plugin counts as one without a body


def gh_schema_key():
    """Hash of the code that shapes cached GitHub answers (gh_slim and its key lists): the gh part of the cache is
    kept across build.py changes only while this stays the same."""
    import inspect
    src = repr((GH_REPO_KEYS, GH_USER_KEYS)) + inspect.getsource(gh_slim)
    return hashlib.sha256(src.encode('utf-8')).hexdigest()[:16]


LOGIC_V = 1  # BUMP when a change here alters what is derived from a plugin body (DERIVE, scan, description, twin sketch):
#              cached values then are stale and every plugin is downloaded again. Other edits keep the cache (a rebuild takes minutes, not 15).


def logic_key():
    """Version of the rules that derive values from a plugin body (LOGIC_V): cached values are valid only for them."""
    return 'v%d' % LOGIC_V


def body_hash(raw):
    return hashlib.sha256(raw).hexdigest()[:16]


def cache_url():
    return PUBLISHED.rsplit('/', 1)[0] + '/probe-cache.json'


def _entry_ok(e):
    return (isinstance(e, dict) and isinstance(e.get('f', ''), str) and isinstance(e.get('i', {}), dict)
            and isinstance(e.get('d', {}), dict) and (e.get('g') is None or (isinstance(e['g'], list) and len(e['g']) == 2)))


def _srch_ok(k, v):
    return (isinstance(v, dict) and isinstance(v.get('t'), int) and isinstance(v.get('n'), int) and isinstance(v.get('h'), list)
            and all(isinstance(h, list) and len(h) == 3 and isinstance(h[0], str) and isinstance(h[2], str) for h in v['h']))


def srch_fresh(v):
    return time.time() - v['t'] < SEARCH_TTL_DAYS * 86400


def srch_usable(v):
    return time.time() - v['t'] < SEARCH_STALE_DAYS * 86400


def load_search_seed():
    """Search pages committed to the repo join the cache (the newer copy of a page wins): CI alone never gets all of them."""
    try:
        with gzip.open(SEARCH_SEED, 'rt', encoding='utf-8') as f:
            seed = json.load(f)
    except Exception as e:
        print('search seed unavailable (%s: %s)' % (type(e).__name__, e))
        return 0
    n = 0
    for k, v in (seed.items() if isinstance(seed, dict) else []):
        if _srch_ok(k, v) and v['t'] > SRCH_PREV.get(k, {'t': 0})['t']:
            SRCH_PREV[k] = v
            n += 1
    print('search seed: %d of %d pages newer than the cache' % (n, len(seed)))
    return n


def load_cache(src):
    """Previous build's cache from a path or URL. Missing / corrupt / other version -> full build (empty cache), never a failure."""
    CACHE_LOAD.clear()
    CACHE_LOAD.update(src=src, status='missing')
    try:
        data = get(src, 60)[2] if re.match(r'https?://', src) else open(src, 'rb').read()
        CACHE_LOAD['status'] = 'corrupt'  # from here on the file was there but unusable
        d = json.loads(data.decode('utf-8'))
        if not isinstance(d, dict) or d.get('v') != CACHE_V:
            raise ValueError('not a v%d probe cache' % CACHE_V)
        CACHE_LOAD['generated_at'] = d.get('generated_at')
        probes, pairs, gh = d.get('probes'), d.get('pairs') or {}, d.get('gh') or {}
        if not isinstance(probes, dict) or not isinstance(pairs, dict) or not isinstance(gh, dict):
            raise ValueError('bad layout')
        if d.get('gh_v') == gh_schema_key():  # answers slimmed by another gh_slim() would lack fields: asked again in full
            GH_PREV.update({k: v for k, v in gh.items() if isinstance(v, dict) and isinstance(v.get('d'), dict) and v.get('e')})
        else:
            print('probe cache: gh_slim() changed since it was written, GitHub API answers are downloaded again')
        CACHE_LOAD['gh'] = len(GH_PREV)
        srch = d.get('search') or {}
        SRCH_PREV.update({k: v for k, v in srch.items() if _srch_ok(k, v)} if isinstance(srch, dict) else {})
        CACHE_LOAD['search'] = len(SRCH_PREV)
        if d.get('logic') != logic_key():
            CACHE_LOAD['status'] = 'logic'
            print('probe cache: build.py changed since it was written, every plugin is downloaded again')
            return False
        CACHE_PREV.update({k: v for k, v in probes.items() if _entry_ok(v)})
        PAIRS_PREV.update({k: v for k, v in pairs.items() if isinstance(v, (int, float))})
        CACHE_LOAD.update(status='ok', probes=len(CACHE_PREV), pairs=len(PAIRS_PREV))
        print('probe cache: %d urls, %d twin pairs, %d GitHub API responses (%s)' % (len(CACHE_PREV), len(PAIRS_PREV), len(GH_PREV), src))
        return True
    except Exception as e:
        CACHE_LOAD['error'] = '%s: %s' % (type(e).__name__, str(e)[:200])
        print('probe cache unavailable (%s: %s): full build' % (type(e).__name__, e))
        return False


def save_cache(path, keep_probes=False, keep_gh=False):
    """Write the cache for the next build: this build's entries (+ the previous ones when that part was skipped).
    -> (bytes, gzipped bytes)."""
    probes = dict(CACHE_PREV) if keep_probes else {}
    probes.update(CACHE_NEW)
    for pid, u in PROBED.items():
        if u in probes and pid in DERIVED:
            probes[u] = dict(probes[u], d={k: v for k, v in DERIVED[pid].items() if not k.startswith('_')})
    gh = dict(GH_PREV) if keep_gh else {}
    gh.update(GH_NEW)
    # search pages are always merged: one build refreshes only some of them (the stalest first, see github_discover())
    queries = {q + '|' for q in CODE_QUERIES}
    srch = {k: v for k, v in dict(SRCH_PREV, **SRCH_NEW).items() if srch_usable(v) and k.rsplit('|', 1)[0] + '|' in queries}
    out = dict(v=CACHE_V, logic=logic_key(), gh_v=gh_schema_key(), generated_at=NOW_TS, probes=probes, pairs=PAIRS_NEW, gh=gh,
               search=srch)
    data = json.dumps(out, ensure_ascii=False, separators=(',', ':'), sort_keys=True).encode('utf-8')
    with open(path, 'wb') as f:
        f.write(data)
    return len(data), len(gzip.compress(data))


def stale(e, u):
    """Due for a full download: STALE_DAYS + crc32(url) % STALE_DAYS days after the last one (stable across processes)."""
    try:
        age = (dt.date.fromisoformat(NOW) - dt.date.fromisoformat(e['f'])).days
    except Exception:
        return True
    return age >= STALE_DAYS + zlib.crc32(u.encode('utf-8')) % STALE_DAYS


def cache_prev(u):
    e = CACHE_PREV.get(u)
    return e if e and not stale(e, u) else None


def validators(h, ent):
    """ent with the ETag / Last-Modified of response headers h (kept from ent when h has none, e.g. on some 304s)."""
    ent = dict(ent)
    for k, hk in (('e', 'ETag'), ('lm', 'Last-Modified')):
        v = h.get(hk) if h is not None else None
        if v:
            ent[k] = v
    return ent


def cget(u, limit, need):
    """GET u, conditional (If-None-Match / If-Modified-Since) when the previous build's entry is fresh and holds the
    cached values `need` names ('i' probe, 'g' discovery). -> (status, headers, body bytes or None on 304, entry or None)."""
    old = cache_prev(u)
    hd = {}
    if old and need in old:
        if old.get('e'):
            hd['If-None-Match'] = old['e']
        if old.get('lm'):
            hd['If-Modified-Since'] = old['lm']
    try:
        st, h, data = get(u, 15, limit, headers=hd)
    except urllib.error.HTTPError as e:
        if e.code == 304 and hd:
            return 304, e.headers, None, old
        raise
    return st, h, data, old


def refetch(p):
    """Download a body again when a value it needs is not cached (or was derived for another name / url)."""
    pid, u = p['id'], PROBED.get(p['id'])
    if not u or (DERIVED.get(pid) or {}).get('_gone'):
        return None
    raw = None
    for attempt in range(REFETCH_TRIES):
        try:
            raw = get(u, 15, PROBE_LIMIT)[2]
            break
        except Exception as e:
            permanent = isinstance(e, urllib.error.HTTPError) and e.code < 500
            if permanent or attempt == REFETCH_TRIES - 1:
                print('refetch %s failed: %s' % (u, e), file=sys.stderr)
                break
            time.sleep(2 * (attempt + 1))
    if raw is None:
        # no body this build: has_body() turns False, so the plugin is treated as one without a body (every value
        # still to be made from it is skipped). '_gone' is not saved: the cached entry stays valid for the next build.
        DERIVED.setdefault(pid, {})['_gone'] = True
        PROBE_STATS['refetch_failed'] += 1
        return None
    PROBE_STATS['refetched'] += 1
    full = raw.decode('utf-8', 'replace')
    d, changed = DERIVED.get(pid) or {}, False
    if body_hash(raw) != (CACHE_NEW.get(u) or {}).get('h'):
        print('warning: %s changed during the build, its cache entry is dropped' % u, file=sys.stderr)
        CACHE_NEW.pop(u, None)
        PROBED.pop(pid, None)
        d, changed = {}, True
        # the probe's sig / size describe the old body: the catalog must not pair them with values of the new one
        s = body_sig(raw)
        if s:
            p['sig'] = {'h': s}
        else:
            p.pop('sig', None)
        if isinstance(p.get('probe'), dict):
            p['probe']['size'] = len(raw)
            p['probe']['lampa'] = bool(re.search(r'\bLampa\b|Lampa\.', full[:120_000]))
    BODIES[pid] = full
    DERIVED[pid] = dict(d, _b=full, ok=bool(full))
    if changed:  # values enrich() already put on p came from the old body, made again from the new one
        if 'scan' in p:
            p['scan'] = dv(p, 'scan')
        ab = dv(p, 'ab')
        if ab:
            p['about'] = ab
        else:
            p.pop('about', None)
    return full


def has_body(p):
    """The probe got a non-empty body (this build, or an unchanged one cached by an earlier build)."""
    b = BODIES.get(p['id'])
    if b is not None:
        return bool(b)
    d = DERIVED.get(p['id']) or {}
    return bool(d.get('ok')) and not d.get('_gone')  # _gone: the body was needed again and could not be downloaded


def _derived(p):
    pid = p['id']
    b = BODIES.get(pid)
    d = DERIVED.get(pid)
    if b is not None and (d is None or d.get('_b') is not b):  # values of another body (tests swap BODIES) are dropped
        d = DERIVED[pid] = {'_b': b, 'ok': bool(b)}
    return d if d is not None else DERIVED.setdefault(pid, {})


def body_now(p):
    b = BODIES.get(p['id'])
    return b if b is not None else refetch(p)


def dv(p, k):
    """DERIVE[k] of the plugin's body: memoised in DERIVED (and so in the cache); the body is downloaded again only
    when the value is missing or was made for another input (url / name). None when there is no body."""
    f = DERIVE[k]
    fn, dep = f if isinstance(f, tuple) else (f, None)
    d = _derived(p)
    inp = p.get(dep) if dep else None
    v = d.get(k, d)  # d itself = "not there"
    if v is not d and dep and not (isinstance(v, list) and len(v) == 2 and v[0] == inp):
        v = d
    if v is d:
        body = body_now(p)
        if body is None:
            return None
        d = _derived(p)
        v = [inp, fn(body, inp)] if dep else fn(body)
        v = json.loads(json.dumps(v))  # the very JSON a cached build reads back (tuples -> lists)
        d[k] = v
    return copy.deepcopy(v[1] if dep else v)


def body_group(body):
    """infer_group()'s last resort: the category whose regex hits the script most (> 2 times), or None."""
    body = CSS_NOISE.sub(' ', body[:30000])  # injected CSS (style, color, background...) is no sign of a UI plugin
    best, hits = None, 2
    for g, rx in CATS_RX:
        n = len(rx.findall(body))
        if n > hits:
            best, hits = g, n
    return best


TWIN_K = 32      # bottom-k sketch size of the twin prefilter (k=32 on 791 x 82 saved bodies: 72 twin pairs, min estimate 0.72, none missed)
TWIN_PRE = 0.5   # sketch estimate below which a pair is not compared exactly (twins need >= TWIN_MIN)


def twin_sketch(body):
    """[shingle count, base64 of the TWIN_K smallest shingle hashes (top 32 bits)]: small enough for the cache."""
    n, s = shingles(body)
    sk = sorted({h >> 32 for h in s})[:TWIN_K]
    return [n, base64.b64encode(b''.join(x.to_bytes(4, 'big') for x in sk)).decode('ascii')]


# values derived from a body, cached per URL: name -> fn(body) or (fn(body, input), plugin field the value also depends on)
DERIVE = {
    'js': lambda b: not NOT_JS.match(b[:200]),
    'nb': lambda b: hashlib.sha1(norm_body(b).encode('utf-8')).hexdigest()[:20],
    'ak': lambda b: ai_key(b),
    'grp': lambda b: body_group(b),
    'tw': lambda b: twin_sketch(b),
    'ab': lambda b: header_about(b),
    'scan': (lambda b, url: scan(b, url), 'url'),
    'si': (lambda b, name: script_info(b, name, bool(header_about(b))), 'name'),
}


# ---------------------------------------------------------------- github discovery
# Repository search: plugin repos that say so in topics / name / description.
QUERIES = ['topic:lampa-plugin', 'topic:lampa-plugins', 'topic:lampa-tv', 'lampa plugin in:name,description fork:false']
# Code search: files calling the Lampa plugin API, wherever they live. One query returns at most 1000 hits,
# so queries above that are split by file size (bytes).
CODE_QUERIES = ['"Lampa.Manifest"', '"Lampa.Plugin"',
                '"Lampa.SettingsApi" size:<15000', '"Lampa.SettingsApi" size:15000..40000', '"Lampa.SettingsApi" size:>40000',
                '"Lampa.Listener.follow" size:<6000', '"Lampa.Listener.follow" size:6000..20000',
                '"Lampa.Listener.follow" size:20000..50000', '"Lampa.Listener.follow" size:>50000']
CODE_PAGE_BUDGET = 60   # code search allows 10 requests / minute: 60 pages ~ 6.5 min
FILES_PER_REPO = 40     # a plugin collection repo rarely has more; anything above is logged
LAMPA_API = re.compile(r'Lampa\.(Plugin|Listener|Template|Settings|SettingsApi|Component|Manifest|Utils|Storage)')
# A plugin is one classic script Lampa loads as is: ES module sources (import / export) are build inputs, not plugins.
ES_MODULE = re.compile(r'^\s*(import\s[\w{*][^;\n]*\sfrom\s|import\s+["\']|export\s+(default|const|function|class|let|var|\{))', re.M)
SKIP_REPOS = {'lampa-source'}  # Lampa itself: its sources call the same API but are not plugins
HUB_REPO = 'sanprojects/lampa-hub'  # the hub itself: its repo holds the unbaked template, it is listed once via SELF below
SELF = dict(url='https://sanprojects.github.io/lampa-hub/lampa-hub.js', name='Хаб расширений', source='github', author='@sanprojects',
            descr='Единый магазин плагинов: все магазины и автопоиск в GitHub, без дублей, с историей версий',
            group='Магазины', repo=HUB_REPO, homepage='https://github.com/' + HUB_REPO)
_TOKEN = []


def gh_token():
    if not _TOKEN:
        tok = os.environ.get('GITHUB_TOKEN') or os.environ.get('GH_TOKEN')
        if not tok:
            try:
                tok = subprocess.run(['gh', 'auth', 'token'], capture_output=True, text=True, timeout=10).stdout.strip() or None
            except Exception:
                tok = None
        _TOKEN.append(tok)
    return _TOKEN[0]


def gh_api(path):
    hd = {'Accept': 'application/vnd.github+json'}
    if gh_token():
        hd['Authorization'] = 'Bearer ' + gh_token()
    return json.loads(get('https://api.github.com' + path, 30, headers=hd)[2])


_last_search = [0.0]
SEARCH_GAPS = []  # searches cut short (rate limit, error, time budget): their results are incomplete, not "0 found"
SEARCH_START = time.time()
SEARCH_DEADLINE = SEARCH_START + 600  # all GitHub searches together get 10 minutes, then the build moves on with what it has


def plog(msg):
    """Progress line for the CI log: time spent / left of the shared search budget."""
    print('[search %3ds, %3ds left] %s' % (time.time() - SEARCH_START, max(0, SEARCH_DEADLINE - time.time()), msg), flush=True)


def gh_search(kind, q, pages, pause=0.0):
    """All pages of one search query (at most 1000 hits). Returns (items, total_count, pages_used)."""
    items, total, used = [], 0, 0
    for page in range(1, 11):
        if used >= pages:
            break
        if time.time() > SEARCH_DEADLINE:
            plog('%s search skipped, time budget spent: %s' % (kind, q))
            SEARCH_GAPS.append('%s %r: time budget spent' % (kind, q))
            break
        if pause:  # global spacing between search calls, also across queries
            wait = _last_search[0] + pause - time.time()
            if wait > 0:
                time.sleep(wait)
        path = '/search/%s?per_page=100&page=%d&q=%s' % (kind, page, urllib.parse.quote(q))
        plog('%s page %d: %s' % (kind, page, q))
        for attempt in range(4):
            try:
                _last_search[0] = time.time()
                d = gh_api(path)
                _last_search[0] = time.time()
                break
            except urllib.error.HTTPError as e:
                if e.code in (403, 429) and attempt < 3 and time.time() + 150 < SEARCH_DEADLINE:  # rate limit: wait it out, honour Retry-After
                    try:
                        ra = int(e.headers.get('Retry-After') or 0)
                    except ValueError:
                        ra = 0
                    plog('rate limited (HTTP %d), waiting %ds, retry %d/3' % (e.code, max(ra, 61) + 30 * attempt, attempt + 1))
                    time.sleep(max(ra, 61) + 30 * attempt)
                    continue
                print('github %s search failed: %s page %d: %s' % (kind, q, page, e), file=sys.stderr)
                SEARCH_GAPS.append('%s %r page %d: %s' % (kind, q, page, e))
                return items, total, used
            except Exception as e:
                print('github %s search failed: %s page %d: %s' % (kind, q, page, e), file=sys.stderr)
                SEARCH_GAPS.append('%s %r page %d: %s' % (kind, q, page, e))
                return items, total, used
        used += 1
        total = d.get('total_count', 0)
        items += d.get('items', [])
        if len(d.get('items', [])) < 100 or len(items) >= min(total, 1000):
            break
    if used >= pages and len(items) < min(total, 1000):
        SEARCH_GAPS.append('%s %r: page budget cut at %d of %d hits' % (kind, q, len(items), min(total, 1000)))
    return items, total, used


def js_path_ok(path):
    p = path.lower()
    return p.endswith('.js') and not p.endswith('.min.js') and not re.search(
        r'(^|/)(node_modules|test|tests|spec|__tests__|\.github|\.?archive|backup|bak|dump|raw|analysis|wwwroot)/', p)


def code_pages(n):
    """Pages one code query has: total_count hits, 100 per page, at most 10 pages (1000 hits)."""
    return max(1, min(10, (min(n, 1000) + 99) // 100))


def code_search(want, fetch=True):
    """Code search hits into want, page by page, with the pages kept in the probe cache (SRCH_*).

    GitHub throttles code search for the Actions token after a few pages (HTTP 429), so each build fetches
    what it can, the stalest pages first, and stops at the first 429 instead of waiting it out. A page this
    build did not fetch is taken from the cache (or the committed seed) while it is younger than SEARCH_STALE_DAYS; only a page with
    neither counts as a gap (and makes carry_over() keep last build's GitHub plugins)."""
    def ts(q, pg):
        v = SRCH_PREV.get('%s|%d' % (q, pg))
        return v['t'] if v else 0

    def npages(q):
        v = SRCH_NEW.get(q + '|1') or SRCH_PREV.get(q + '|1')
        return code_pages(v['n']) if v else 1

    def order(t):  # never fetched first, page 1 of every query before deeper pages (so no query waits on another), then stalest
        return ts(*t), t[1] != 1

    todo = sorted(((q, pg) for q in CODE_QUERIES for pg in range(1, npages(q) + 1)), key=order)
    budget, stop = CODE_PAGE_BUDGET, None
    while fetch and todo and stop is None:
        q, pg = todo.pop(0)
        if budget <= 0:
            stop = 'page budget used up'
            break
        if time.time() > SEARCH_DEADLINE:
            stop = 'time budget spent'
            break
        wait = _last_search[0] + 8.0 - time.time()  # code search allows 10 requests / minute
        if wait > 0:
            time.sleep(wait)
        path = '/search/code?per_page=100&page=%d&q=%s' % (pg, urllib.parse.quote(q + ' language:JavaScript'))
        budget -= 1
        try:
            _last_search[0] = time.time()
            d = gh_api(path)
        except urllib.error.HTTPError as e:
            if e.code in (403, 429):
                stop = 'rate limited (HTTP %d) at %r page %d' % (e.code, q, pg)
            else:
                print('github code search failed: %s page %d: %s' % (q, pg, e), file=sys.stderr)
            continue
        except Exception as e:
            print('github code search failed: %s page %d: %s' % (q, pg, e), file=sys.stderr)
            continue
        finally:
            _last_search[0] = time.time()
        n = d.get('total_count', 0)
        SRCH_NEW['%s|%d' % (q, pg)] = {'t': int(time.time()), 'n': n, 'h': [
            [it['repository']['full_name'], 1 if it['repository'].get('fork') else 0, it['path']] for it in d.get('items', [])]}
        if pg == 1:  # the query grew: its new pages join the never-fetched ones; shrank: drop the pages it no longer has
            have = {p for qq, p in todo if qq == q}
            todo = [t for t in todo if t[0] != q or t[1] <= code_pages(n)]
            todo = sorted(todo + [(q, p) for p in range(2, code_pages(n) + 1) if p not in have and '%s|%d' % (q, p) not in SRCH_NEW],
                          key=order)
    if stop:
        print('github code search stopped: %s; %d pages left to cached results' % (stop, len(todo)))
    fresh = cached = 0
    for q in CODE_QUERIES:
        hits, missing, total = [], [], None
        for pg in range(1, npages(q) + 1):
            k = '%s|%d' % (q, pg)
            v = SRCH_NEW.get(k)
            if v:
                fresh += 1
            else:
                v = SRCH_PREV.get(k)
                if v and srch_usable(v):
                    cached += 1
                else:
                    missing.append(pg)
                    continue
            total = v['n'] if total is None else total
            hits += v['h']
        if missing:
            SEARCH_GAPS.append('code %r: pages %s neither fetched nor cached' % (q, ','.join(map(str, missing))))
        print('github code    %-55s total %4s  got %4d%s' % (q, total if total is not None else '?', len(hits),
                                                         '  (missing pages %s)' % missing if missing else ''))
        for full, fork, path in hits:
            if fork or not js_path_ok(path) or full.split('/')[-1].lower() in SKIP_REPOS or full.lower() == HUB_REPO:
                continue
            if full in want and want[full] is None:
                continue  # already listed in full through jsDelivr
            want.setdefault(full, set()).add(path)
    SEARCH_STATS.update(fresh=fresh, cached=cached, stopped=stop)
    print('github code search: %d pages fetched, %d from cache' % (fresh, cached))


SEARCH_STATS = {}


def github_discover(known_keys):
    repos, want = {}, {}   # full_name -> repo meta;  full_name -> set of file paths (None = list the repo via jsDelivr)
    for q in QUERIES:
        items, total, _ = gh_search('repositories', q, 10)
        print('github repos   %-55s total %4d  got %4d' % (q, total, len(items)))
        for r in items:
            if not (r.get('fork') or r.get('archived') or r['name'].lower() in SKIP_REPOS or r['full_name'].lower() == HUB_REPO):
                repos[r['full_name']] = r
                want.setdefault(r['full_name'], None)
    if gh_token():
        code_search(want)
    else:
        print('github code search skipped: no token')
        code_search(want, fetch=False)

    def meta(name):  # code search hits carry a stripped repository object: fetch the full one
        return repos.get(name) or gh_cached('/repos/' + name)

    def files(name):
        r = meta(name)
        if r.get('_err'):
            SEARCH_GAPS.append('repo %s: %s' % (name, r.get('_err')))
            return name, r, [], 0
        if r.get('fork') or r.get('archived'):
            return name, r, [], 0
        br = r.get('default_branch') or 'main'
        if want[name] is None:
            try:
                fl = json.loads(get('https://data.jsdelivr.com/v1/package/gh/%s@%s/flat' % (name, br), 30)[2]).get('files', [])
            except Exception as e:
                SEARCH_GAPS.append('jsDelivr listing %s: %s' % (name, e))
                return name, r, [], 0
            paths = [f['name'].lstrip('/') for f in fl if js_path_ok(f['name']) and 400 < f['size'] < 800_000]
        else:
            paths = list(want[name])
        # top-level files first and version / test copies last, so the FILES_PER_REPO cut keeps distinct plugins
        paths.sort(key=lambda x: (x.count('/'), bool(VER_TAIL.search(os.path.splitext(os.path.basename(x))[0])), x.lower()))
        return name, r, paths[:FILES_PER_REPO], max(0, len(paths) - FILES_PER_REPO)

    with cf.ThreadPoolExecutor(16) as ex:
        listed = list(ex.map(files, list(want)))
    cands, dropped = [], []
    for name, r, paths, extra in listed:
        if extra:
            dropped.append('%s +%d' % (name, extra))
        for path in paths:
            cands.append((name, r, path))
    print('github repos %d, candidate files %d%s' % (len(want), len(cands), ('; over %d files per repo, dropped: %s' % (FILES_PER_REPO, ', '.join(dropped))) if dropped else ''))

    def fetch(c):
        name, r, path = c
        br = r.get('default_branch') or 'main'
        owner, rn = name.split('/')
        cdn = jsd(name, br, urllib.parse.quote(path))
        urls = [cdn]
        if r.get('has_pages'):  # prefer GitHub Pages when the repo publishes; fall back to jsDelivr when the file is not served there
            site = 'https://%s.github.io/' % owner.lower()
            urls.insert(0, site + (urllib.parse.quote(path) if rn.lower() == owner.lower() + '.github.io' else rn + '/' + urllib.parse.quote(path)))
        for u in urls:
            if key(u) in known_keys or key(cdn) in known_keys:
                return None
            try:
                st, h, raw, prev = cget(u, 400_000, 'g')
            except Exception:
                continue
            if st == 304:  # unchanged since the previous build: its verdict stands
                CACHE_NEW[u] = validators(h, prev)
                _HITS[u] = (st, h, None, prev)
                ok, nb = prev['g']
            else:
                body = raw.decode('utf-8', 'replace')
                ok = bool(LAMPA_API.search(body) and not ES_MODULE.search(body))
                nb = DERIVE['nb'](body)
                hb = body_hash(raw)
                same = bool(prev and prev.get('h') == hb)
                ent = dict(prev) if same else {'h': hb, 'f': NOW}
                ent['g'] = [ok, nb]
                CACHE_NEW[u] = validators(h, ent)
                if len(raw) < 400_000:  # complete body: probe() reuses this download
                    _HITS[u] = (st, h, raw, prev)
            return (u, nb) if ok else None
        return None

    with cf.ThreadPoolExecutor(24) as ex:
        got = list(ex.map(fetch, cands))
    out, seen, nsame, nnot = [], {}, 0, 0
    order = sorted(range(len(cands)), key=lambda i: -(cands[i][1].get('stargazers_count') or 0))  # identical copies: keep the most starred
    for i in order:
        if not got[i]:
            nnot += 1
            continue
        url, h = got[i]  # h: hash of the body with whitespace removed
        if h in seen:
            nsame += 1
            continue
        seen[h] = url
        name, r, path = cands[i]
        out.append(dict(url=url, name=os.path.splitext(os.path.basename(path))[0], source='github',
                        author='@' + r['owner']['login'], group='Найдено в GitHub',
                        repo=name, stars=r.get('stargazers_count'), pushed=(r.get('pushed_at') or '')[:10],
                        created=(r.get('created_at') or '')[:10], topics=r.get('topics') or None, found=True,
                        license=(r.get('license') or {}).get('spdx_id'), homepage=r.get('html_url')))
    print('github found %d plugins; skipped: %d known / unreachable / not a Lampa plugin, %d identical copies' % (len(out), nnot, nsame))
    return out


# ---------------------------------------------------------------- static safety scan
# Heuristic only: it looks for patterns that deserve a human look, it cannot prove a script is safe.
SAFE_HOSTS = re.compile(r'(?:^|\.)(?:github\.io|github\.com|githubusercontent\.com|jsdelivr\.net|cub\.(?:red|watch|rip)|lampa\.(?:mx|stream)|'
                        r'themoviedb\.org|tmdb\.org|imdb\.com|kinopoisk\.(?:ru|dev)|w3\.org|googleapis\.com|gstatic\.com|google\.com|'
                        r'cloudflare\.com|unpkg\.com|youtube\.com|youtu\.be|ytimg\.com|apple\.com|mozilla\.org|mozilla\.com|jquery\.com|'
                        r'example\.com|schema\.org|bwa\.(?:to|ad)|skaz\.tv|skaztv\.online|spotify\.com|shikimori\.(?:one|io|me))$', re.I)
RE_URLHOST = re.compile(r"""['"`](?:https?:)?//([a-z0-9][a-z0-9.-]{1,60}\.[a-z]{2,12}|\d{1,3}(?:\.\d{1,3}){3})(?::\d+)?(?:[/'"`?#]|$)""", re.I)
# Storage keys holding credentials: Lampa / CUB account, TorrServer and IPTV logins, the hub's own settings (GitHub token).
SECRET_READ = re.compile(r"""\bLampa\.Storage\.get\(\s*['"](?:account(?:_user|_token)?|cub_token|torrserver_(?:password|login)|iptv_(?:password|login)|lampa_hub_settings)['"]"""
                         r"""|\blocalStorage\.getItem\(\s*['"](?:account|token|cub_token|lampa_hub_settings)""", re.I)
# Ways a script can send something out (fetch / XHR / jQuery / Lampa.Reguest / beacon / image pixel / socket).
SEND = re.compile(r'\bfetch\s*\(|\bXMLHttpRequest\b|\$\.(?:ajax|post|get|getJSON)\s*\(|\bReguest\b|\.(?:silent|native)\s*\(|'
                  r'\bsendBeacon\s*\(|\bnew\s+Image\b|\bWebSocket\s*\(')
STEAL_WINDOW = 2000  # chars around a credential read searched for a send call and a foreign host
SCAN_RULES = [  # (code, severity, regex); no lookbehind in new rules, so they can be ported to the ES5 client
    ('miner', 'risk', re.compile(r'\b(?:coinhive|cryptonight|coin-?imp|minero|webminer)\b', re.I)),
    ('stealer', 'risk', SECRET_READ),  # kept only when exfil() finds a send to a foreign host next to the read, see scan()
    ('eval', 'warn', re.compile(r"""(?<![\w.$])eval\s*\(|\bnew\s+Function\s*\(|\bsetTimeout\(\s*['"]|\bsetInterval\(\s*['"]""")),
    ('obf', 'warn', re.compile(r'\b_0x[0-9a-f]{4,}\b|\beval\(function\(p,a,c,k,e|\\x[0-9a-f]{2}(?:\\x[0-9a-f]{2}){12,}', re.I)),
    ('cookie', 'warn', re.compile(r'\bdocument\.cookie\b')),
    ('beacon', 'warn', re.compile(r'\bsendBeacon\s*\(')),
    ('write', 'warn', re.compile(r'\bdocument\.write(?:ln)?\s*\(')),
    ('ipurl', 'warn', re.compile(r"""['"]https?://(\d{1,3}(?:\.\d{1,3}){3})\b""")),  # private / loopback IPs are skipped in scan()
    ('tracker', 'warn', re.compile(r'\bgoogle-analytics\.com\b|\bgoogletagmanager\.com\b|\bgtag\s*\(|\bmc\.yandex\.(?:ru|com|by|kz)\b|'
                                   r'\bym\s*\(\s*\d{5,}|\bcounter\.yadro\.ru\b|\bliveinternet\.ru/(?:click|hit)|'
                                   r'\btop-fwz1\.mail\.ru\b|\bhotjar\.com\b|\bmixpanel\b|\bamplitude\.com\b|\bclarity\.ms\b|'
                                   r'\bmatomo\b|\bpiwik\b|\bstatcounter\.com\b|\bplausible\.io\b|\bcloudflareinsights\.com\b', re.I)),
    ('proxy', 'info', re.compile(r'\bcors-anywhere\b|\bcorsproxy\.(?:io|org)\b|\ballorigins\.win\b|\bapi\.codetabs\.com/v1/proxy|'
                                 r'\bthingproxy\b|\bcors\.bridged\.cc\b|\bcors\.eu\.org\b|\bcrossorigin\.me\b|\bproxy\.cors\.sh\b|'
                                 r'\bcors\.lol\b|\bcors-proxy\b', re.I)),
    ('loader', 'info', re.compile(r"""\bputScript\s*\(|\$\.getScript\b|\bimportScripts\s*\(|\bcreateElement\(\s*['"]script['"]\s*\)""")),
]


def local_host(h):
    """True for loopback / private / link-local addresses: a LAN TorrServer or proxy, not an outside server."""
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return h in ('localhost',) or h.endswith(('.local', '.lan', '.localhost'))
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified


def foreign_hosts(txt):
    return {m.group(1).lower() for m in RE_URLHOST.finditer(txt) if not SAFE_HOSTS.search(m.group(1)) and not local_host(m.group(1))}


SEND_ARGS = 400  # chars after a send call that count as its arguments (url / headers / data)
# Host in a string without '//', glued to a scheme at run time: Lampa.Utils.protocol() + 'cdn.host.uz/api/'
RE_PROTOHOST = re.compile(r"""protocol\(\)\s*\+\s*['"]([a-z0-9][a-z0-9.-]{1,60}\.[a-z]{2,12})(?::\d+)?[/'"]""", re.I)


def file_hosts(txt):
    """foreign_hosts() of the whole body plus hosts written without '//' after Lampa.Utils.protocol()."""
    return foreign_hosts(txt) | {h.lower() for h in RE_PROTOHOST.findall(txt) if not SAFE_HOSTS.search(h) and not local_host(h)}


def var_sent(txt, name, a, b):
    """The variable `name` is used in the arguments of a send call in txt[a:b] (not one whose literal destination is
    only SAFE_HOSTS / local), or glued into a URL there ('&id=' + x, '/' + x)."""
    name = re.escape(name)
    use = re.compile(r'(?<![\w$.])' + name + r'(?![\w$])')
    if re.search(r"""['"][^'"\n]*[=/?&]['"]\s*\+\s*(?:[\w$.]+\(\s*){0,3}""" + name + r'(?![\w$])', txt[a:b]):
        return True
    for s in SEND.finditer(txt, a, b):
        args = txt[s.start():s.end() + SEND_ARGS]
        u = use.search(args)
        if not u:
            continue
        lit = {h.group(1).lower() for h in RE_URLHOST.finditer(args[:u.start()])}
        if lit and all(SAFE_HOSTS.search(h) or local_host(h) for h in lit):
            continue  # sent to the plugin's own CUB / a LAN server
        return True
    return False


def exfil(txt):
    """A credential read with a send call within STEAL_WINDOW chars of it, and either
    - a non-SAFE_HOSTS, non-local host literal in that window too, or
    - the variable holding the read value is used in the send's arguments or glued into a URL ('&id=' + x, '/' + x)
      within the window, the send has no SAFE_HOSTS-only literal destination, and the body talks to a foreign host
      anywhere (the destination is often a config value defined far away: api_url + 'x').
    The variable is followed for 2 * STEAL_WINDOW chars. One hop through a getter: the read sits in `function f(` that
    returns the variable, and `y = f()` is sent the same way within STEAL_WINDOW chars after the call (the send may be
    far from the read then)."""
    hosts = None
    for m in SECRET_READ.finditer(txt):
        a, b = max(0, m.start() - STEAL_WINDOW), m.end() + STEAL_WINDOW
        near = SEND.search(txt, a, b)
        if near and foreign_hosts(txt[a:b]):
            return True
        v = re.search(r'([A-Za-z_$][\w$]*)\s*=\s*[^;={}]{0,60}$', txt[max(0, m.start() - 80):m.start()])
        if not v or v.group(1) in ('var', 'let', 'const'):
            continue
        hit = bool(near) and var_sent(txt, v.group(1), m.end(), m.end() + 2 * STEAL_WINDOW)  # a module-level value is used further away
        if not hit:
            fn = list(re.finditer(r'\bfunction\s+([A-Za-z_$][\w$]*)\s*\(', txt[max(0, m.start() - 600):m.start()]))
            ret = re.search(r'\breturn\b[^;]*?(?<![\w$.])' + re.escape(v.group(1)) + r'(?![\w$])', txt[m.end():m.end() + 600])
            if fn and ret and not re.search(r'\bfunction\b', txt[m.end():m.end() + ret.start()]):
                for c in re.finditer(r'([A-Za-z_$][\w$]*)\s*=\s*' + re.escape(fn[-1].group(1)) + r'\s*\(\s*\)', txt):
                    if var_sent(txt, c.group(1), c.end(), c.end() + STEAL_WINDOW):
                        hit = True
                        break
        if hit:
            if hosts is None:
                hosts = file_hosts(txt)
            if hosts:
                return True
    return False


def scan(txt, url):
    """-> {'v': 'ok'|'warn'|'risk', 'f': [codes], 'h': [external hosts], 'n': host count}."""
    found = {}
    for code, sev, rx in SCAN_RULES:
        if code == 'ipurl':
            hit = any(not local_host(m.group(1)) for m in rx.finditer(txt))
        elif code == 'stealer':
            hit = rx.search(txt) and exfil(txt)  # reading a token is normal (CUB, TorrServer); sending it out is not
        else:
            hit = rx.search(txt)
        if hit:
            found[code] = sev
    if url.startswith('http://'):
        found['http'] = 'warn'
    hosts = sorted(foreign_hosts(txt))
    sev = 'risk' if 'risk' in found.values() else 'warn' if 'warn' in found.values() else 'ok'
    return {'v': sev, 'f': sorted(found), 'h': hosts[:8], 'n': len(hosts)}


def header_about(txt):
    """First block comment of the script, trimmed (None when there is none worth showing)."""
    m = re.match(r'\s*/\*+([\s\S]{20,1500}?)\*/', txt)
    if m:
        t = re.sub(r'^\s*\*+ ?', '', m.group(1), flags=re.M)
        t = re.sub(r'[ \t]+', ' ', t).strip()
        if len(t) >= 20:
            return t[:700]
    return None


# ---------------------------------------------------------------- GitHub: source resolution, metadata, README
def gh_from_url(url):
    """(owner, repo|None, branch|None, path) for URLs that point into GitHub (raw / jsDelivr / Pages / blob)."""
    p = urllib.parse.urlsplit(url)
    h, path = p.netloc.lower(), p.path.lstrip('/')
    if h == 'raw.githubusercontent.com' and path.count('/') >= 3:
        o, r, b, rest = path.split('/', 3)
        return o, r, b, rest
    if h == 'cdn.jsdelivr.net' and path.startswith('gh/'):
        m = re.match(r'gh/([^/@]+)/([^/@]+)(?:@([^/]+))?/(.+)$', path)
        if m:
            return m.group(1), m.group(2), m.group(3), m.group(4)
    if h in ('github.com', 'www.github.com'):
        m = re.match(r'([^/]+)/([^/]+)/(?:raw|blob)/([^/]+)/(.+)$', path)
        if m:
            return m.groups()
    if h.endswith('.github.io'):
        return h[:-len('.github.io')], None, None, path
    return None


_RC = {}


GH_REPO_KEYS = ('full_name', 'name', 'fork', 'archived', 'has_pages', 'default_branch', 'stargazers_count', 'forks_count', 'pushed_at',
                'created_at', 'topics', 'html_url', 'open_issues_count', 'description')
GH_USER_KEYS = ('login', 'created_at', 'type', 'followers', 'public_repos')


def gh_slim(path, d):
    """The part of a GitHub API response the build reads (kept in the probe cache), or None for paths that are not cached."""
    parts = path.split('?')[0].strip('/').split('/')
    if parts[0] == 'users' and len(parts) == 2:
        return {k: d[k] for k in GH_USER_KEYS if k in d}
    if parts[0] != 'repos' or len(parts) < 3:
        return None
    if len(parts) == 3:
        out = {k: d[k] for k in GH_REPO_KEYS if k in d}
        if isinstance(d.get('owner'), dict):
            out['owner'] = {'login': d['owner'].get('login')}
        if isinstance(d.get('license'), dict):
            out['license'] = {'spdx_id': d['license'].get('spdx_id')}
        return out
    if parts[3] == 'readme' and len(parts) == 4:
        if not d.get('content'):
            return {}
        try:
            md = base64.b64decode(d['content']).decode('utf-8', 'replace')
        except Exception:
            md = ''
        return {'path': d.get('path'), 'md': md}
    if parts[3] == 'branches':
        return {'commit': {'sha': (d.get('commit') or {}).get('sha')}}
    return None


def gh_cached(path):
    """GitHub API GET, once per build; repo / user / README / branch answers are kept in the probe cache with their ETag,
    so the next build asks with If-None-Match and a 304 (free for the rate limit) reuses the kept answer."""
    if path not in _RC:
        old = GH_PREV.get(path)
        hd = {'Accept': 'application/vnd.github+json'}
        if gh_token():
            hd['Authorization'] = 'Bearer ' + gh_token()
        if old:
            hd['If-None-Match'] = old['e']
        try:
            st, h, data = get('https://api.github.com' + path, 30, headers=hd)
            d = json.loads(data)
            slim = gh_slim(path, d) if isinstance(d, dict) else None
            if slim is not None:
                GH_STATS['200'] += 1
                if h.get('ETag'):
                    GH_NEW[path] = {'e': h['ETag'], 'd': slim}
                d = slim
            _RC[path] = d
        except urllib.error.HTTPError as e:
            if e.code == 304 and old:
                GH_STATS['304'] += 1
                GH_NEW[path] = dict(old, e=e.headers.get('ETag') or old['e'])
                _RC[path] = copy.deepcopy(old['d'])
            else:
                _RC[path] = {'_err': e.code}
        except Exception as e:
            _RC[path] = {'_err': str(e)}
    return _RC[path]


def resolve_repo(p):
    """Set p['repo'] (+ _branch / _path) when the plugin URL itself identifies a GitHub repository."""
    r = gh_from_url(p['url'])
    if not r:
        return
    owner, repo, branch, path = r
    if repo is None:  # <owner>.github.io/<repo>/<path>  or  <owner>.github.io/<path>
        seg = path.split('/', 1)
        cands = [(seg[0], seg[1])] if len(seg) == 2 else []
        cands.append((owner + '.github.io', path))
        for rn, rest in cands:
            if gh_cached('/repos/%s/%s' % (owner, rn)).get('full_name'):
                repo, path = rn, rest
                break
        if not repo:
            return
    p['repo'] = '%s/%s' % (owner, repo)
    if branch:
        p['_branch'] = branch
    p['_path'] = path


GENERIC = {'index', 'plugin', 'main', 'all', 'app', 'script', 'lampa', 'plugins', 'test', 'a', 'e', 'f', 'l', 'o', 't', 'tv', 'tmp', 'my', 'num', 'x'}


def norm_body(t):
    return re.sub(r'\s+', '', t)


def search_source(p, budget):
    """Plugin on a third-party host: look for the very same file on GitHub (code search by file name + exact body match)."""
    base = os.path.basename(urllib.parse.urlsplit(p['url']).path)
    if not has_body(p) or not base.endswith('.js') or os.path.splitext(base)[0].lower() in GENERIC or budget[0] <= 0:
        return
    want = dv(p, 'nb')
    if want is None:  # the body could not be downloaded again: nothing to compare the found files with
        return
    budget[0] -= 1
    time.sleep(6.5)  # code search: 10 requests / minute
    d = gh_cached('/search/code?per_page=10&q=' + urllib.parse.quote('filename:%s Lampa' % base))
    best = None
    for it in d.get('items', [])[:8]:
        repo = it['repository']['full_name']
        raw = 'https://raw.githubusercontent.com/%s/HEAD/%s' % (repo, urllib.parse.quote(it['path']))
        try:
            raw_body = get(raw, 15, 1_000_000)[2]
        except Exception:
            continue
        got = raw_body.decode('utf-8', 'replace')
        if DERIVE['nb'](got) == want:
            meta = gh_cached('/repos/' + repo)
            if meta.get('fork'):
                continue
            sc = meta.get('stargazers_count', 0)
            if not best or sc > best[0]:
                best = (sc, repo, it['path'], meta.get('default_branch') or 'main', body_sig(raw_body))
    if best:
        p['repo'], p['_path'], p['_branch'] = best[1], best[2], best[3]
        p['_exact'] = True
        p['_sig_new'] = best[4]  # equal only after norm_body(): whitespace may differ, so the moved url gets its own sig.h


def jsd(repo, branch, path):
    return 'https://cdn.jsdelivr.net/gh/%s@%s/%s' % (repo, branch, path)


BADGE = re.compile(r'shields\.io|badgen|badge|travis-ci|codecov|codacy|forthebadge|visitor-badge|seeyoufarm|/workflows/|\.svg(?:[?#]|$)|'
                   r'buymeacoffee|ko-fi|patreon|paypal|opencollective|sponsor|avatars\.|/logo|favicon|emoji', re.I)
GH_BLOB = re.compile(r'^https://github\.com/([^/]+/[^/]+)/(?:blob|raw)/([^/]+)/(.+?)(?:\?raw=true)?$')


def readme_image(md, repo, branch, rpath):
    """First real picture of the README (badges / svg / logos skipped), as an https URL the Lampa WebView can load."""
    base_dir = os.path.dirname(rpath)
    for m in re.finditer(r'!\[[^\]]*\]\(\s*<?([^)\s>]+)|<img\b[^>]*?\ssrc=["\']([^"\']+)', md, re.I):
        u = (m.group(1) or m.group(2) or '').strip()
        if not u or BADGE.search(u):
            continue
        g = GH_BLOB.match(u)
        if g:
            u = jsd(g.group(1), g.group(2), g.group(3))
        elif not re.match(r'^[a-z]+:', u) and not u.startswith('//'):
            rel = u.lstrip('/') if u.startswith('/') else os.path.normpath(os.path.join(base_dir, u))
            u = jsd(repo, branch, rel)
        if u.startswith('https://') and u.isascii() and re.search(r'\.(?:png|jpe?g|gif|webp)(?:[?#]|$)|githubusercontent\.com|github\.com/user-attachments', u, re.I):
            return u
    return None


def enrich_repo(repo):
    """Repo + owner metadata and the README, or None when the API does not know the repo."""
    d = gh_cached('/repos/' + repo)
    if not d.get('full_name'):
        return None
    out = dict(repo=d['full_name'], stars=d.get('stargazers_count', 0), forks=d.get('forks_count', 0), pushed=(d.get('pushed_at') or '')[:10],
               created=(d.get('created_at') or '')[:10], archived=bool(d.get('archived')) or None, license=(d.get('license') or {}).get('spdx_id'),
               topics=d.get('topics') or None, homepage=d.get('html_url'), issues=d.get('open_issues_count'), branch=d.get('default_branch') or 'main',
               gdescr=d.get('description'), fork=bool(d.get('fork')) or None)
    if out['license'] == 'NOASSERTION':
        out['license'] = None
    o = gh_cached('/users/' + d['owner']['login'])
    if o.get('login'):
        out.update(owner_created=(o.get('created_at') or '')[:10], owner_type=o.get('type'), owner_followers=o.get('followers'), owner_repos=o.get('public_repos'))
    rd = gh_cached('/repos/%s/readme' % repo)
    if rd.get('content') or 'md' in rd:  # the API answer, or its slimmed copy (gh_slim) when it came through the cache
        md = rd.get('md') or ''
        if 'md' not in rd:
            try:
                md = base64.b64decode(rd['content']).decode('utf-8', 'replace')
            except Exception:
                md = ''
        out['readme_path'] = rd.get('path') or 'README.md'
        out['rimg'] = readme_image(md, repo, out['branch'], out['readme_path'])
        out['_md'] = md  # build time only: each plugin of a shared README takes its own section (readme_parts)
    return out


# ---------------------------------------------------------------- categories for plugins found on GitHub
CATS = [  # (group, regex) — matched in this order against name / description / topics / header, then repo description, then the script
    # \b (between letters, see LETTER_B) around common words that occur inside other words or in any script (ui, sync, menu,
    # color, style, tool, fix, remote...); a leading \b on Russian stems; distinctive names (rezka, torrserver, netflix) unbounded
    ('18+', r'\b(?:porn\w*|xxx|nsfw|adult|sisi|erotic\w*)\b|18\+|\bпорно|\bэрот'),
    ('Торренты', r'torrent|torrserver|jackett|prowlarr|kinozal|rutor|rutracker|\btransmission\b|\bторрент'),
    ('TMDB Proxy', r'tmdb[ _-]?proxy|proxy[ _-]?tmdb'),
    ('Радио', r'\bradio\b|\bрадио'),
    ('Музыка', r'\bmusic\b|spotify|deezer|\bмузык'),
    ('Медиасерверы', r'jellyfin|\bplex\b|\bemby\b|medi[ao][ _-]?server|\bмедиасервер'),
    ('Интеграции', r'trakt|simkl|shikimori|\bmal\b|myanimelist|telegram|discord|\bmqtt\b|home ?assistant|webhook|\bsync\b|\bсинхрон|\bинтеграц'),
    ('ТВ', r'iptv|\bepg\b|\btv ?channels?\b|\bтелевид|\bтелеканал|\bплейлист'),
    ('Онлайн', r'online|\bонлайн|balanser|\bбалансер|rezka|filmix|kodik|collaps|alloha|videocdn|lampac|vkvideo|\bvk ?видео|kinopub|\bstream(?:s|ing)?\b|\bпарсер'),
    ('Управление', r'\bremote\b|\bпульт|\bуправлен|hotkey|\bkeyboard\b|\bклавиатур|gamepad|\bmouse\b|\bnavigation\b|\bнавигац|bookmark|\bзакладк|\bbackup\b|\bresume\b|\bпродолж'),
    # finer slices of what used to be one huge «Интерфейс» / «Инструменты» (833 + 397 plugins): first match wins, so these go before them
    ('Рейтинги', r'\bratings?\b|\bрейтинг|imdb|kinopoisk|\bкинопоиск|\bkp\b|\brate\b'),
    ('Трейлеры', r'\btrailers?\b|\bтрейлер'),
    ('Субтитры и звук', r'subtitle|\bсубтитр|\bsubs\b|\baudio\b|\btracks?\b|\bаудио|\bозвуч|\bdub(?:bing)?\b|opensubs'),
    ('Логотипы и постеры', r'\blogos?\b|\bлоготип|\bposters?\b|\bпостер|\bbackdrops?\b'),
    ('Подборки', r'\bcollections?\b|\bподборк|\bstudios?\b|\bстуди|\bcategor\w*|\bкатегор|\bnetworks?\b'),
    ('Темы и оформление', r'\bthemes?\b|\bтем[аы]\b|\bskins?\b|netflix|apple ?tv|\bcolou?rs?\b|\bцвет|\bstyles?\b|\bcss\b|\banimations?\b|\bанимац|\bbackgrounds?\b|\bфон|\bglass|\bоформлен|\bdesign\b|\bдизайн'),
    ('Карточка фильма', r'cardify|\bcards?\b|\bкарточк|\bbuttons?\b|\bкнопк'),
    ('Меню и настройки', r'\bmenu\b|\bменю|\bsettings?\b|\bнастройк|\bsidebar\b'),
    ('Плеер', r'\bplayer\b|\bплеер|\btimecode|\bskip\b|\bintro\b|\bquality\b|\bкачеств|\bpreload'),
    ('Интерфейс', r'interface|\bинтерфейс|\bui\b|\bthemes?\b|\bтем[аы]\b|\bskins?\b|\bstyles?\b|\bcss\b|\bratings?\b|\bрейтинг|netflix|\bposters?\b|\bпостер|\bmenu\b|\bменю'
                  r'|\blogos?\b|\bлоготип|\bcolou?rs?\b|\bцвет|\banimations?\b|\bанимац|\bbackgrounds?\b|\bфон|\bstudios?\b|\bстуди|\bcollections?\b|\bподборк|\bhome ?screen\b|\bглавн'),
    ('Инструменты', r'\btools?\b|\butils?\b|\bdebug\b|\bconsole\b|subtitle|\bсубтитр|\bplayer\b|\bплеер|\bquality\b|\bкачеств|\bfix(?:es)?\b|\bpatch\b|\bисправ|\bfilters?\b|\bфильтр|\bspeed\b|\bскорост|preload'),
]
def letter_b(rx):
    """\b between a letter and a non-letter (so online_mod.js and torrent2 match): a \b before |, ) or the end closes a word."""
    return re.sub(r'\\b(?=[|)]|$)', lambda m: r'(?![^\W\d_])', rx).replace(r'\b', r'(?<![^\W\d_])')


CATS_RX = [(g, re.compile(letter_b(rx), re.I)) for g, rx in CATS]
CSS_NOISE = re.compile(r'<style\b.*?</style>|[\w-]+\s*:\s*[^;{}\'"\n]*;|\bstyle\s*=|\.(?:style|css)\b|\bcss\s*\(|[\'"]<?style>?[\'"]'
                       r'|\bclass\s*=\s*\\?[\'"][^\'"]*[\'"]|[\w-]*(?:__|--)[\w-]+', re.I | re.S)  # CSS rules, style tags, class names (menu__item)


def infer_group(p, topics, repo_descr):
    head = ' '.join(x for x in (p.get('name'), p.get('descr'), ' '.join(topics or []), p.get('about'), os.path.basename(p.get('_path') or p['url'])) if x)
    for g, rx in CATS_RX:
        if rx.search(head):
            return g
    for g, rx in CATS_RX:
        if repo_descr and rx.search(repo_descr):
            return g
    return (dv(p, 'grp') if has_body(p) else None) or 'Разное'


TRUSTED_SOURCES = ('lampaplugins', 'skaztv', 'k03mad', 'bylampa', 'lampaguide')  # the five stores the hub is built from


def sort_key(p):
    """alive first (a probed url that did not answer 200 goes last, trusted or not), then trusted, then GitHub stars
    (more first), then last update (newer first), then GitHub account age (older first)."""
    upd = p.get('updated') or p.get('pushed') or '0000-00-00'
    dead = bool(p.get('probe')) and p['probe'].get('http') != 200
    return (dead, not p.get('trusted'), -(p.get('stars') or 0), [-ord(c) for c in upd], p.get('owner_created') or '9999-99-99', p['name'].lower())


SIG_REPO_BUDGET = 150  # GitHub API calls per run for sig.c (one per repo + branch), trusted / most starred first


def commit_sigs(todo, budget=SIG_REPO_BUDGET):
    """sig.c: the commit whose copy of the file is exactly the probed body (sig.h), so '@<sha>' installs the checked code.

    todo: [(plugin, repo, branch, path)] for URLs naming a branch (jsDelivr / raw / blob). One API call per repo+branch
    (its head commit, through gh_cached) within budget and only with a token; the file at that commit is then read from
    raw.githubusercontent.com (no API quota) and c is set only when its hash equals sig.h."""
    if not todo or not gh_token():
        return 0
    heads = {}
    for p, repo, br, _ in todo:
        if (repo, br) in heads:
            continue
        if re.fullmatch(r'[0-9a-f]{40}', br):
            heads[(repo, br)] = br  # already pinned to a commit
            continue
        if budget <= 0:
            continue
        budget -= 1
        d = gh_cached('/repos/%s/branches/%s' % (repo, urllib.parse.quote(br, safe='')))
        if d.get('_err') in (403, 429):
            break  # rate limited: leave the rest without c
        heads[(repo, br)] = ((d.get('commit') or {}).get('sha') or '') if not d.get('_err') else ''

    def check(t):
        p, repo, br, path = t
        sha = heads.get((repo, br))
        if not sha:
            return 0
        try:
            st, _, body = get('https://raw.githubusercontent.com/%s/%s/%s' % (repo, sha, urllib.parse.quote(urllib.parse.unquote(path))), 15, PROBE_LIMIT)
        except Exception:
            return 0
        if st == 200 and body_sig(body) == p['sig']['h']:
            p['sig']['c'] = sha
            return 1
        return 0

    with cf.ThreadPoolExecutor(16) as ex:
        return sum(ex.map(check, todo))


def enrich(plugins, search_budget=40, donors=frozenset(), ext=None):
    """Resolve GitHub sources, pull repo / owner / README data, regroup discovered plugins, scan scripts, mark trusted,
    describe plugins the stores do not (see 'descriptions'). donors: ids whose description came from a trusted store."""
    for p in plugins:
        resolve_repo(p)
    budget = [search_budget]
    for p in plugins:
        if not p.get('repo'):
            search_source(p, budget)
    meta = {r: enrich_repo(r) for r in sorted({p['repo'] for p in plugins if p.get('repo')})}
    per_repo = {}  # plugins per repo: a repo description describes the plugin only when the repo holds just that one
    for p in plugins:
        if p.get('repo'):
            per_repo[p['repo'].lower()] = per_repo.get(p['repo'].lower(), 0) + 1
    nsrc = nsw = 0
    todo = []
    twins = find_twins(plugins, donors)
    ext = ext or {'entries': {}}
    ai = load_ai_descr()
    cnt = {}

    def described(p, text, dsrc, **extra):
        p['descr'], p['dsrc'] = text, dsrc
        p.update(extra)
        cnt[dsrc] = cnt.get(dsrc, 0) + 1

    for p in plugins:
        body = has_body(p)  # the values below come from the script, or from the cache when it did not change (dv)
        sd = None
        if body:
            scan_v = dv(p, 'scan')  # dv() -> None: the body was needed again and could not be downloaded
            if scan_v is not None:
                p['scan'] = scan_v
            ab = dv(p, 'ab')
            if ab:
                p['about'] = ab
            sd, hints = dv(p, 'si') or (None, None)
            if hints:
                p['hints'] = hints
                cnt['hints.in'] = cnt.get('hints.in', 0) + bool(hints.get('in'))
                cnt['hints.set'] = cnt.get('hints.set', 0) + bool(hints.get('set'))
        if not p.get('descr') and sd and sd[1] != 'header':
            described(p, *sd)
        if not p.get('descr') and p['id'] in twins:
            described(p, twins[p['id']]['descr'], 'twin', descr_from=twins[p['id']]['id'])
        m = meta.get(p.get('repo')) if p.get('repo') else None
        if p.get('repo') and not m:
            p.pop('repo')
        if m:
            nsrc += 1
            for k, v in m.items():
                if v is not None and k not in ('gdescr', 'readme_path', 'branch', 'rimg', '_md'):
                    p[k] = v
            rp = readme_parts(p, m, per_repo.get(m['repo'].lower(), 0) > 1)
            if not p.get('img') and rp.get('img'):
                p['img'] = rp['img']
                cnt['img'] = cnt.get('img', 0) + 1
            elif not p.get('img') and rp.get('cover'):
                p['cover'] = rp['cover']
                cnt['cover'] = cnt.get('cover', 0) + 1
            if m.get('readme_path'):
                p['rd'] = '%s@%s/%s' % (m['repo'], m['branch'], m['readme_path'])
                if rp.get('rd_anchor'):
                    p['rd_anchor'] = rp['rd_anchor']
                    cnt['rd_anchor'] = cnt.get('rd_anchor', 0) + 1
            if not p.get('descr') and m.get('gdescr') and per_repo.get(m['repo'].lower(), 0) <= 1:
                p['descr'] = m['gdescr']
            if not p.get('descr') and rp.get('descr') and usable(rp['descr'], p.get('name')):
                described(p, rp['descr'], 'readme')
            if p.pop('_exact', False) and p.get('_path'):  # identical file on GitHub: install from there instead of a third-party host
                new = jsd(m['repo'], m['branch'], p['_path'])
                if key(new) != p['id']:
                    p['mirrors'] = sorted({p['url']} | set(p.get('mirrors') or []) - {new})
                    p['url'] = new
                    if p.get('_sig_new'):
                        p['sig'] = {'h': p['_sig_new']}  # sig.h must describe the body at p.url, which the client hashes
                    else:
                        p.pop('sig', None)
                    nsw += 1
            if p.get('found'):
                p['group'] = infer_group(p, m.get('topics'), m.get('gdescr') if m.get('gdescr') != p.get('descr') else None)
        if not p.get('descr'):
            d = ext_descr(p, ext)
            if d:
                described(p, d, 'store')
            elif sd:
                described(p, *sd)  # the top comment, only for scripts without a header block comment (about)
        if not p.get('descr') and body:
            a = ai.get(dv(p, 'ak'))
            if a and (a.get('d') or '').strip():
                p['adescr'] = a['d'].strip()[:200]
                cnt['ai.hits'] = cnt.get('ai.hits', 0) + 1
            else:
                cnt['ai.miss'] = cnt.get('ai.miss', 0) + 1
        if p.get('found') and p['group'] == 'Найдено в GitHub':
            p['group'] = infer_group(p, p.get('topics'), None)
        if p.get('found') and m and (p['name'].lower() in GENERIC or len(p['name']) <= 2):  # generic file name -> prefer the repo name
            rn = m['repo'].split('/')[1]
            p['name'] = rn if p['name'].lower() in ('index', 'plugin', 'main') else '%s (%s)' % (rn, p['name'])
        h = urllib.parse.urlsplit(p['url']).netloc.lower()
        p['domain'] = h[4:] if h.startswith('www.') else h
        if p['domain'] == 'cdn.jsdelivr.net' and '/gh/' in p['url']:
            p['domain'] = 'github.com'  # jsDelivr is only the transport; the source is the GitHub repo
        p['trusted'] = True if any(s in TRUSTED_SOURCES for s in p.get('sources', [])) else None
        if p.get('sig') and p.get('repo') and p.get('_branch') and p.get('_path'):
            todo.append((p, p['repo'], p['_branch'], p['_path']))
        for k in [k for k in p if k.startswith('_') or p[k] is None]:
            del p[k]
    plugins.sort(key=sort_key)
    print('descriptions: %s; twin donors %d; ai_descr.json %d entries' % (', '.join('%s %d' % kv for kv in sorted(cnt.items())), len(donors), len(ai)))
    todo.sort(key=lambda t: sort_key(t[0]))
    print('sig.c (commit of the checked file) for', commit_sigs(todo), 'of', len(todo), 'plugins with a branch url')
    return nsrc, nsw


# ---------------------------------------------------------------- descriptions from the script, README, twins, other stores
# Order for a plugin without a store description (dsrc says where the text came from; the store text has no dsrc):
#   script manifest / «Описание:» label -> twin (same code as a trusted-store plugin) -> repo description (single-plugin repo)
#   -> README (first paragraph / own section) -> another store's JSON (ext_stores.json) -> top comment of the script
#   -> build/ai_descr.json (adescr, a separate field). Every step is text-only static analysis: scripts are never executed.
JS_STR = r"""(?:'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"|`([^`]*)`)"""
JS_TR = r"""(?:[\w$.]*\.)?(?:translate|langGet|t|_t|tr|lang|i18n|getLang)\(\s*['"]([\w.\-]+)['"]\s*\)"""
LANG_ENTRY = re.compile(r"""(?<![\w.\-'"])['"]?([\w.\-]+)['"]?\s*:\s*\{\s*((?:['"]?[a-z]{2}['"]?\s*:\s*""" + JS_STR + r"""\s*,?\s*)+)\}""")
LANG_VAL = re.compile(r"""['"]?([a-z]{2})['"]?\s*:\s*""" + JS_STR)
CODEISH = re.compile(r'[{};=<>]|function|\bvar\b|=>|https?://|\$\(')
COMMENTS = re.compile(r"""("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`)|/\*[\s\S]*?\*/|//[^\n]*""")


def strip_comments(t):
    """JS without comments; string literals are kept whole, so '//' inside 'https://…' survives."""
    return COMMENTS.sub(lambda m: m.group(1) or ' ', t)


def js_unesc(s):
    try:
        return json.loads('"' + s.replace('"', '\\"').replace("\\'", "'") + '"')
    except Exception:
        return s


def js_sval(m, base=1):
    return next((g for g in m.groups()[base - 1:base + 2] if g is not None), None)


def lang_map(t):
    """Lang.add-style dictionaries: key -> text (ru, else en, else uk, else the first language)."""
    out = {}
    for m in LANG_ENTRY.finditer(t):
        vals = {lm.group(1): js_unesc(js_sval(lm, 2) or '') for lm in LANG_VAL.finditer(m.group(2))}
        v = vals.get('ru') or vals.get('en') or vals.get('uk') or next(iter(vals.values()), None)
        if v and m.group(1) not in out:
            out[m.group(1)] = v
    return out


def js_text(expr, L):
    """string literal / translate('key') / a concatenation of them -> text"""
    parts = []
    for m in re.finditer(JS_STR + '|' + JS_TR, expr or ''):
        v = L.get(m.group(4)) if m.group(4) else js_unesc(js_sval(m) or '')
        if v and v.strip():
            parts.append(v.strip())
    return ' '.join(parts) or None


def obj_field(objtxt, field):
    m = re.search(r"""(?<![\w/])['"]?""" + field + r"""['"]?\s*:\s*((?:""" + JS_STR + '|' + JS_TR + r"""|\s*\+\s*|\.concat\(|\)|\s)+)""", objtxt)
    return m.group(1) if m else None


def usable(s, name):
    """Looks like a human sentence, not code / an URL / the plugin name again."""
    s = (s or '').strip()
    if len(s) < 15 or CODEISH.search(s) or len(re.findall(r'[A-Za-zА-Яа-яЁёІіЇїЄє]', s)) < 10:
        return False
    return s.lower().strip(' .') != (name or '').lower()


MANIFEST_OBJ = re.compile(r"manifest\w*\s*=\s*\{|Manifest\.plugins(?:\.push\(|\s*=\s*)\{")


def manifest_descr(t, name, L):
    """@description, the manifest object's description (whole body, Lang keys resolved), else the old 120K-slice regex."""
    m = re.search(r"@description\s+([^\n]+)", t[:20000])
    if m and usable(m.group(1), name):
        return m.group(1).strip().rstrip('*/ ').strip()
    for mo in MANIFEST_OBJ.finditer(t):
        o = t[mo.end():mo.end() + 1500]
        d = js_text(obj_field(o, 'description'), L)
        if usable(d, name):
            return d
        c = re.search(r"//\s*description\s*:\s*" + JS_STR, o)
        if c and usable(js_sval(c), name):
            return js_sval(c)
    m = re.search(r"\bdescription['\"]?\s*:\s*['\"]([^'\"\n]{8,200})['\"]", t[:120_000])  # the pre-manifest-parser rule
    return m.group(1).strip() if m and usable(m.group(1), name) else None


def clean_comment(c):
    lines = []
    for ln in c.splitlines():
        ln = re.sub(r'^\s*(?://+|\*+)\s?', '', ln)
        ln = re.sub(r'[═║╔╗╚╝╠╣─━│┌┐└┘]+', ' ', ln).strip()
        if not ln or re.match(r'@(?:version|author|autor|license|grant|match|namespace|icon|require|run-at|homepage|updateURL|downloadURL)\b', ln):
            continue
        ln = re.sub(r'^@(?:name|description|desc|summary)\s+', '', ln)
        if re.match(r'^(?:eslint|jshint|global|prettier|use strict|[=\-#*─━_~]{3,})', ln, re.I) or re.match(r'^https?://\S+$', ln):
            continue
        if re.match(r'^(?:v(?:ersion)?\s*[\d.]+|\d{4}-\d\d-\d\d.*|copyright.*|MIT.*|license.*|'
                    r'(?:версия|version|автор|author|опис|описание|description)\s*:?\s*$)', ln, re.I):
            continue
        lines.append(ln)
    return ' '.join(lines)[:500]


LABEL = re.compile(r'(?://|\*)\s*(?:Описание|Description|Опис|Назначение|Purpose|What it does|Что делает)\s*[:\-—]\s*([^\n]{10,400})'
                   r'((?:\n\s*(?://|\*)(?!\s*@)\s*[^\n:]{3,200}){0,3})', re.I)


def label_descr(t, name):
    """«Описание: …» / «Опис: …» / «Description: …» inside a comment of the first 20 KB."""
    for m in LABEL.finditer(t[:20000]):
        s = clean_comment(m.group(1) + m.group(2))
        if usable(s, name):
            return s
    return None


PRE_CODE = re.compile(r"""^\s*(?:(?:;?\s*(?:\(\s*function\s*\([^)]*\)\s*\{|\(\s*\(\s*\)\s*=>\s*\{|!function\s*\([^)]*\)\s*\{)\s*)|['"]use strict['"];?\s*|//[^\n]*\n\s*)*$""")
# a comment that names a code step, not the plugin ("Защита от повторной загрузки", "Polyfills ...", "IIFE - ...")
CODE_NOTE = re.compile(r'^(?:\d+[.)]\s|\d+(?:\.\d+)+\s|верси|версі|changed\b|инициализ|определени|защит|захист|проверк|перевір|добавля|додаєм|функци|функці|кеш|конфигур|'
                       r'настройк|налаштуван|опци|polyfill|полифил|поліфіл|iife|основн|головн|ждем|чека|интеграц|legacy|generated|'
                       r'standard|adding|вставь|список|main\b|init|config|helper|utils?\b|constants?\b|global)', re.I)
ABOUT_WORD = re.compile(r'плагин|плагін|plugin|lampa|лампа|добавля|додає|показыва|показує|скрыва|прихову|позволя|дозволя|'
                        r'\badds?\b|\bshows?\b|\bhides?\b|allows|\s[—–]\s|\s-\s', re.I)
CHANGELOG = re.compile(r'(?:^|\s)(?:changelog|история изменений|изменения|что нового|fix(?:ed)?:|исправлен|v\d+\.\d+)', re.I)


def top_comment(t, name):
    """A comment before any code (an IIFE opener / 'use strict' may precede it); changelogs are skipped."""
    head = t[:6000]
    for m in re.finditer(r'/\*+([\s\S]{10,3000}?)\*/|(?:^[ \t]*//[^\n]*\n)+', head, re.M):
        if not PRE_CODE.match(head[:m.start()]):
            break
        s = clean_comment(m.group(1) or m.group(0))
        if CHANGELOG.search(s[:80]):
            continue
        if CODE_NOTE.match(s) or len(s.split()) < 4 or not ABOUT_WORD.search(s):
            continue
        if usable(s, name) and re.search(r'[А-Яа-яЁёІіЇїЄє]{4}|[A-Za-z]{4,}\s+[A-Za-z]{3,}', s):
            return s[:400]
    return None


# hints: where the plugin plugs into Lampa (labels shown after «Встраивается:») and its settings (after «Настройки:»)
HOOKS = [
    ('Онлайн-просмотр', re.compile(r"""type\s*:\s*['"]video['"]|onContextLauch|Manifest\.plugins""")),
    ('Карточка фильма', re.compile(r"""Listener\.follow\(\s*['"]full['"]""")),
    ('Меню', re.compile(r"""menu\s+\.menu__list|\.menu__list['"]?\)|Lampa\.Menu\.add""")),
    ('Свой экран', re.compile(r"""Lampa\.Component\.add\s*\(""")),
    ('Источник каталога', re.compile(r"""Api\.sources\.\w+\s*=(?!=)|Api\.sources\[[^\]]+\]\s*=(?!=)""")),
    ('Плеер', re.compile(r"""Lampa\.Player(?:Video|Panel|Playlist)?\.listener""")),
    ('Торренты', re.compile(r"""Lampa\.Torrent\b|torrserver|Lampa\.Parser""", re.I)),
    ('ТВ-каналы', re.compile(r"""#EXTM3U|(?<![.\-\w])iptv\b(?![-_])|\bepg\b""", re.I)),
    ('Главная', re.compile(r"""ContentRows\.add""")),
    ('Оформление', re.compile(r"""<style|document\.createElement\(\s*['"]style|Template\.add\(\s*['"][^'"]*(?:css|style)""", re.I)),
]
SETTINGS_HOOK = re.compile(r'SettingsApi\.add(?:Component|Param)')
HINT_S = r"""(['"`])((?:(?!\1)[^\\\n]|\\.){3,160})\1"""
RX_COMP = re.compile(r"""addComponent\(\s*\{[\s\S]{0,400}?\bname\s*:\s*(?:Lampa\.Lang\.translate\(\s*)?""" + HINT_S)
RX_PARAM = re.compile(r"""field\s*:\s*\{[\s\S]{0,200}?\bname\s*:\s*(?:Lampa\.Lang\.translate\(\s*)?""" + HINT_S)
CYR = re.compile(r'[А-Яа-яЁёІіЇїЄє]')


def hint_text(s, L):
    s = L.get(s, s).replace("\\'", "'").replace('\\"', '"').replace('\\n', ' ')
    s = re.sub(r'<[^>]+>', '', s).strip()
    if not s or s.startswith(('http', '#', '.', '$')) or CODEISH.search(s) or (re.fullmatch(r'[\w.\-$]+', s) and not CYR.search(s)):
        return None
    return s[:60]


def code_hints(code, L):
    """{'in': [...], 'set': '...'} from a comment-free body, or None."""
    t = code[:600_000]
    labels = [lab for lab, rx in HOOKS if rx.search(t)]
    comps = list(dict.fromkeys(x for x in (hint_text(m.group(2), L) for m in RX_COMP.finditer(t)) if x))
    params = list(dict.fromkeys(x for x in (hint_text(m.group(2), L) for m in RX_PARAM.finditer(t)) if x))
    st = None
    if params:
        st = ', '.join(params[:5]) + ('…' if len(params) > 5 else '')
        if comps:
            st = 'Раздел «%s»: %s' % (comps[0], st)
    elif comps:
        st = 'Раздел «%s»' % comps[0]
    elif SETTINGS_HOOK.search(t):
        labels.append('Настройки')
    h = {}
    if labels:
        h['in'] = labels
    if st:
        h['set'] = st
    return h or None


NOT_JS = re.compile(r'\s*<(?:!doctype|html|head|body)\b', re.I)  # a hosting error page served instead of the script


def script_info(body, name, has_about):
    """(descr, dsrc) from the script itself, and the code hints. Lang keys are resolved once per body."""
    if NOT_JS.match(body[:200]):
        return None, None
    code = strip_comments(body)
    L = lang_map(code[:600_000])
    hints = code_hints(code, L)
    d = manifest_descr(body, name, L)
    if d:
        return (d[:400], 'manifest'), hints
    d = label_descr(body, name)
    if d:
        return (d[:400], 'label'), hints
    if not has_about:  # with a header comment the client already shows its first line (desc-1)
        d = top_comment(body, name)
        if d:
            return (d, 'header'), hints
    return None, hints


# README: the plugin's own section of a shared README, the first paragraph of a single-plugin one
INSTALL = re.compile(r'установ|install|добав\w* (?:в|плагин)|настройк\w* *[→>-]|расширени|extensions|addon url|адрес|ссылк|копир|clone|npm |pip |docker|```', re.I)


def md_clean(s):
    s = re.sub(r'<[^>]+>', ' ', s)
    s = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', s)
    s = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', s)
    s = re.sub(r'https?://\S+', '', s)
    s = re.sub(r'[`*_>#|]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def prose_ok(t):
    t = md_clean(t)
    return t if len(t) >= 40 and len(re.findall(r'[A-Za-zА-Яа-яЁёІіЇїЄє]', t)) / max(1, len(t)) > 0.6 else None


def md_blocks(md):
    md = re.sub(r'(?s)<!--.*?-->', '', md)
    out, para, code = [], [], False

    def flush():
        if para:
            out.append(('p', ' '.join(para)))
            para.clear()

    for ln in md.split('\n'):
        if re.match(r'\s*(```|~~~)', ln):
            flush()
            code = not code
            continue
        if code:
            continue
        h = re.match(r'\s{0,3}(#{1,6})\s+(.*)', ln) or re.match(r'\s*<h([1-6])', ln, re.I)
        if h:
            flush()
            out.append(('h', ln))
            continue
        li = re.match(r'\s*(?:[-*+]|\d+[.)])\s+(.*)', ln)
        if li:
            flush()
            out.append(('li', li.group(1)))
            continue
        if not ln.strip():
            flush()
            continue
        para.append(ln.strip())
    flush()
    return out


def md_prose(md, first_only):
    txt = []
    for k, t in md_blocks(md):
        if k in ('p', 'li') and not INSTALL.search(t):
            ok = prose_ok(t)
            if ok:
                if first_only:
                    return ok[:400]
                txt.append(ok)
    return ' '.join(txt)[:400] or None


def md_slug(t):
    """The client's mdSlug() (lampa-hub.src.js): lower case, punctuation dropped, spaces to '-'."""
    return re.sub(r'[^a-z0-9Ѐ-ӿ _-]', '', t.lower().strip(JS_WS)).replace(' ', '-')


def md_section(md, url):
    """(heading slug, section text) of the README part that names the plugin file, or None.
    Headings are parsed like the client's mdBlocks() (comments / script / style dropped, level capped at 3), so
    rdSection(rd_anchor) finds the same heading. rdSection() takes the FIRST heading with the slug, so only a slug that
    occurs once in the README is used: a repeated subheading ('### Установка' under every plugin) gives way to the
    nearest higher-level heading with a unique slug, and to None when there is none."""
    base = os.path.basename(urllib.parse.urlsplit(url).path)
    stem = os.path.splitext(base)[0]
    if not base:
        return None
    pats = [re.escape(base)] + ([r'(?<![\w/.-])' + re.escape(stem) + r'(?![\w])'] if len(stem) >= 4 else [])
    rx = re.compile('|'.join(pats), re.I)
    md = re.sub(r'<!--[\s\S]*?-->', '', md.replace('\r', ''))
    md = re.sub(r'<(script|style)[\s\S]*?</\1>', '', md, flags=re.I)
    lines = md.split('\n')
    heads, code = [], False
    for i, ln in enumerate(lines):
        if re.match(r'\s*(```|~~~)', ln):
            code = not code
        elif not code:
            h = re.match(r'^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$', ln)
            if h and h.group(2).strip():
                heads.append((i, min(len(h.group(1)), 3), h.group(2).strip()))
    uses = {}
    for h in heads:
        uses[md_slug(h[2])] = uses.get(md_slug(h[2]), 0) + 1
    for i, ln in enumerate(lines):
        if not rx.search(ln):
            continue
        prev = [h for h in heads if h[0] <= i]
        if not prev:
            return None
        k = len(prev) - 1
        while not md_slug(prev[k][2]) or uses[md_slug(prev[k][2])] > 1:  # walk up to a parent heading with a unique slug
            k = next((j for j in range(k - 1, -1, -1) if prev[j][1] < prev[k][1]), -1)
            if k < 0:
                return None
        s, lv, title = prev[k]
        nxt = [h for h in heads if h[0] > s and h[1] <= lv]
        e = nxt[0][0] if nxt else len(lines)
        sib = any(h[1] == lv and h[0] != s for h in heads)  # one of several same-level sections: the last may span half the README
        if not (s == i or (lv >= 2 and (sib or e - s < len(lines) / 2))):  # a lone heading spanning most of the README is not the plugin's own
            return None
        return md_slug(title), '\n'.join(lines[s + 1:e])
    return None


def readme_parts(p, m, multi):
    """img / cover / descr / rd_anchor for one plugin from its repo README (m = enrich_repo() result)."""
    md, out = m.get('_md') or '', {}
    if not multi:
        if m.get('rimg'):
            out['img'] = m['rimg']
        out['descr'] = md_prose(md, True)
        return out
    sec = md_section(md, p['url'])
    if sec:
        out['rd_anchor'] = sec[0]
        out['img'] = readme_image(sec[1], m['repo'], m['branch'], m.get('readme_path') or 'README.md')
        out['descr'] = md_prose(sec[1], False)
    if not out.get('img') and m.get('rimg'):
        out['cover'] = m['rimg']  # the repo's picture, not this plugin's: shown in the plugin window, not as its card image
    return out


# twins: the same code as a plugin a trusted store describes
TWIN_MIN = 0.8
TWIN_FULL = 2000  # bodies with fewer shingles are compared in full, larger ones on a 1/8 hash sample
GENERIC_DESCR = re.compile(r'^(lampa ?pla?gins?|plugins?|github\.io page|lampa|my lampa plugins?|lampa-plugins.*|.{0,24})$', re.I)


def shingles(body):
    w = re.findall(r'[\w$]+|[^\s\w]', body)
    h8 = lambda t: int.from_bytes(hashlib.blake2b(t.encode('utf-8', 'replace'), digest_size=8).digest(), 'big')  # stable across runs, unlike hash()
    full = {h8(' '.join(w[i:i + 8])) for i in range(0, max(1, len(w) - 8))}
    return len(full), (full if len(full) <= TWIN_FULL else {h for h in full if h % 8 == 0})


def jaccard(a, b):
    (na, sa), (nb, sb) = a, b
    if na > TWIN_FULL or nb > TWIN_FULL:
        sa, sb = ({h for h in s if h % 8 == 0} if n <= TWIN_FULL else s for n, s in ((na, sa), (nb, sb)))
    return len(sa & sb) / max(1, len(sa | sb))


def sketch_est(a, b):
    """Jaccard estimate from two twin_sketch() values (bottom-k of the union)."""
    unb = lambda s: {int.from_bytes(x[i:i + 4], 'big') for x in (base64.b64decode(s),) for i in range(0, len(x), 4)}
    sa, sb = unb(a[1]), unb(b[1])
    u = sorted(sa | sb)[:TWIN_K]
    return sum(1 for h in u if h in sa and h in sb) / max(1, len(u))


_SH = {}  # plugin id -> shingles() of its body, this build only


def twin_jaccard(r, d):
    """Exact jaccard() of two plugins' bodies; cached by body pair (ai_key) in the probe cache.
    None when a body it needs could not be downloaded again: the pair is skipped and not cached."""
    ka, kb = dv(r, 'ak'), dv(d, 'ak')
    if ka is None or kb is None:
        return None
    k = ka + kb
    j = PAIRS_PREV.get(k)
    if j is None:
        for p in (r, d):
            if p['id'] not in _SH:
                body = body_now(p)
                _SH[p['id']] = shingles(body) if body is not None else None
        if _SH[r['id']] is None or _SH[d['id']] is None:
            return None
        j = jaccard(_SH[r['id']], _SH[d['id']])
    PAIRS_NEW[k] = j
    return j


def find_twins(plugins, donor_ids):
    """recipient id -> donor plugin, for plugins without a description whose code is >= 0.8 Jaccard (token 8-shingles)
    to a plugin whose description came from a trusted store (never from a repo description / README / script).
    A bottom-k sketch (cached per body) skips pairs that cannot be twins; the exact Jaccard is cached per body pair."""
    js = lambda p: has_body(p) and dv(p, 'js')
    donors = [p for p in plugins if p['id'] in donor_ids and js(p) and p.get('descr')
              and not GENERIC_DESCR.match(p['descr'].strip()) and any(s in TRUSTED_SOURCES for s in p.get('sources', []))]
    recips = [p for p in plugins if not p.get('descr') and js(p)]
    if not donors or not recips:
        return {}
    sk = {p['id']: dv(p, 'tw') for p in donors + recips}
    donors = [p for p in donors if sk[p['id']] is not None]  # None: the body could not be downloaded again
    recips = [p for p in recips if sk[p['id']] is not None]
    donors.sort(key=lambda p: sk[p['id']][0])
    sizes = [sk[p['id']][0] for p in donors]
    import bisect
    out = {}
    for r in recips:
        n = sk[r['id']][0]
        if n < 20:
            continue
        best = None
        for d in donors[bisect.bisect_left(sizes, n * TWIN_MIN):bisect.bisect_right(sizes, n / TWIN_MIN)]:
            if d['id'] == r['id']:
                continue
            if (n <= TWIN_FULL) == (sk[d['id']][0] <= TWIN_FULL) and sketch_est(sk[r['id']], sk[d['id']]) < TWIN_PRE:
                continue
            j = twin_jaccard(r, d)
            if j is not None and j >= TWIN_MIN and (not best or j > best[0]):
                best = (j, d)
        if best:
            out[r['id']] = best[1]
    _SH.clear()
    return out


# descriptions from other stores' JSON / JS files found by GitHub code search (cached in build/ext_stores.json)
EXT_FILE = os.path.join(ROOT, 'build', 'ext_stores.json')
EXT_QUERIES = ['available_lampa extension:json', '"descr" "link" lampa extension:json', 'itemON lampa addParam']
EXT_PAGES = 2  # code search pages per build for new store files (10 requests / minute); the cache holds the rest
EXT_LK = ('link', 'url', 'file', 'src', 'href', 'plugin', 'script')
EXT_DK = ('descr', 'description', 'desc', 'about', 'summary')
EXT_RJS = [re.compile(r'''(?:file|url|link)\s*:\s*["'`]([^"'`]+?\.js[^"'`]*)["'`][^{}]{0,400}?(?:desc|description|descr)\s*:\s*["'`]([^"'`]{10,})''', re.S),
           re.compile(r'''(?:desc|description|descr)\s*:\s*["'`]([^"'`]{10,})["'`][^{}]{0,400}?(?:file|url|link)\s*:\s*["'`]([^"'`]+?\.js[^"'`]*)''', re.S)]


def ext_from_text(t):
    """(plugin url, description) pairs from a store file: JSON lists, bylampa-style addParam(itemON, description), JS objects."""
    out = []

    def walk(o):
        if isinstance(o, dict):
            low = {k.lower(): v for k, v in o.items() if isinstance(k, str)}
            u = next((low[k] for k in EXT_LK if isinstance(low.get(k), str) and low[k].strip()), None)
            d = next((low[k] for k in EXT_DK if isinstance(low.get(k), str) and len(low[k].strip()) >= 10), None)
            if u and d:
                out.append((u, d))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    try:
        walk(json.loads(t))
    except Exception:
        pass
    for b in re.split(r'SettingsApi\.addParam\(', t)[1:]:
        m = re.search(r"itemON\(\s*['\"]([^'\"]+)['\"]", b)
        d = re.search(r"description:\s*['\"]((?:[^'\"\\]|\\.){10,})['\"]", b)
        if m and d:
            out.append((m.group(1), d.group(1)))
    out += [(a, b) for a, b in EXT_RJS[0].findall(t)] + [(a, b) for b, a in EXT_RJS[1].findall(t)]
    return [(u.strip(), re.sub(r'\s+', ' ', d).strip()[:300]) for u, d in out if u.strip().startswith(('http://', 'https://'))]


def ext_key_alt(k):
    """jsDelivr / raw copies of an <owner>.github.io repo are the same file as <owner>.github.io/<path>."""
    m = re.match(r'cdn\.jsdelivr\.net/gh/([^/]+)/([^/@]+)(?:@[^/]+)?/(.+)', k) or re.match(r'raw\.githubusercontent\.com/([^/]+)/([^/]+)/[^/]+/(.+)', k)
    if m and m.group(2).lower() == m.group(1).lower() + '.github.io':
        return m.group(1).lower() + '.github.io/' + m.group(3)
    return k


EXT_JS = re.compile(r'\.js(?:\?|$)', re.I)  # plugin scripts only: store files also list m3u / json / pages


def ext_add(ext, src, text):
    n = 0
    for u, d in ext_from_text(text):
        if not valid_url(u) or not EXT_JS.search(key(u)):
            continue
        k = key(u)
        if k not in ext['entries']:
            ext['entries'][k] = {'d': d, 'src': src}
            n += 1
    return n


def load_ext_stores():
    try:
        ext = json.load(open(EXT_FILE, encoding='utf-8'))
    except Exception:
        ext = {}
    ext.setdefault('files', {})
    ext.setdefault('entries', {})
    return ext


def refresh_ext_stores(ext, pages=EXT_PAGES):
    """A few code search pages for store files that are new or changed since the cache: their entries are added in memory only
    (the CI checkout is not committed back; refresh the cache file with a local run). Never counts as a catalog search gap."""
    if not gh_token():
        return 0
    n = 0
    for q in EXT_QUERIES[:pages]:
        time.sleep(7)  # code search: 10 requests / minute
        try:
            d = gh_api('/search/code?per_page=100&q=' + urllib.parse.quote(q))
        except Exception as e:
            print('ext stores: search failed: %s: %s' % (q, e), file=sys.stderr)
            break
        for it in d.get('items', []):
            src = it['repository']['full_name'] + '/' + it['path']
            if ext['files'].get(src) == (it.get('sha') or '')[:12]:
                continue
            try:
                text = get('https://raw.githubusercontent.com/%s/HEAD/%s' % (it['repository']['full_name'], urllib.parse.quote(it['path'])),
                           20, 2_000_000)[2].decode('utf-8', 'replace')
            except Exception:
                continue
            ext['files'][src] = (it.get('sha') or '')[:12]
            n += ext_add(ext, src, text)
    return n


def ext_descr(p, ext):
    ent = ext['entries']
    for u in [p['url']] + (p.get('mirrors') or []):
        k = key(u)
        e = ent.get(k) or ent.get(ext_key_alt(k))
        if e and usable(e['d'], p.get('name')) and not GENERIC_DESCR.match(e['d']):
            return e['d']
    return None


# build/ai_descr.json: {sha256(body)[:12]: {"d": short Russian description, "m": "model / run tag"}}, written by an offline run
AI_FILE = os.path.join(ROOT, 'build', 'ai_descr.json')


def ai_key(body):
    return hashlib.sha256(body.encode('utf-8')).hexdigest()[:12]


def load_ai_descr():
    try:
        d = json.load(open(AI_FILE, encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


# lampaguide plugin pages: the «Возможности плагина» block -> ldescr (detail window only)
EMOJI = re.compile('[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍⃣]+')


def lg_features(text):
    i = text.find('id="features"')
    if i < 0:
        return None
    sec = text[i:text.find('</section>', i)]
    items = []
    for h4, p in re.findall(r'<h4[^>]*>(.*?)</h4>\s*<p[^>]*>(.*?)</p>', sec, re.S):
        h4, p = (re.sub(r'\s+', ' ', EMOJI.sub('', html.unescape(re.sub(r'<[^>]+>', '', x)))).strip() for x in (h4, p))
        if h4 or p:
            items.append('%s — %s' % (h4, p) if h4 and p else h4 or p)
    s = '; '.join(items)
    if len(s) > 600:
        s = s[:599].rsplit(' ', 1)[0].rstrip(';,— ') + '…'
    return s or None


def fetch_ldescr(plugins):
    todo = [p for p in plugins if (p.get('page') or '').startswith('https://lampaguide.com/')]

    def one(p):
        try:
            return lg_features(get(p['page'], 20, 600_000)[2].decode('utf-8', 'replace'))
        except Exception:
            return None

    n = 0
    with cf.ThreadPoolExecutor(8) as ex:
        for p, s in zip(todo, ex.map(one, todo)):
            if s:
                p['ldescr'] = s
                n += 1
    return n, len(todo)


# ---------------------------------------------------------------- output
PUBLISHED = 'https://sanprojects.github.io/lampa-hub/catalog.json'
SHRINK_LIMIT = 0.9  # a new catalog under 90% of the published one is a broken build (e.g. GitHub search rate-limited), not news


def previous_catalog():
    """The catalog that is live now (None if unreachable): the baseline for carry-over and the shrink guard."""
    try:
        st, _, data = get(PUBLISHED, timeout=60)
        d = json.loads(data.decode('utf-8'))
        if st != 200 or not isinstance(d.get('plugins'), list):
            return None
        for p in d['plugins']:
            p.setdefault('id', key(p['url']))  # published entries omit id when it equals key(url), see out_entry()
        return d
    except Exception as e:
        print('published catalog unavailable:', e, file=sys.stderr)
        return None


CARRY_MAX = 28  # runs a plugin may be carried over without being re-found (4 runs a day -> a week)


def file_sig(p):
    """repo + file path of a GitHub-hosted plugin, whatever host serves it (jsDelivr, raw, Pages)."""
    u = re.sub(r'^https?://', '', p.get('url') or '')
    m = (re.match(r'cdn\.jsdelivr\.net/gh/([^/]+/[^/@]+)(?:@[^/]+)?/(.+)', u) or re.match(r'raw\.githubusercontent\.com/([^/]+/[^/]+)/[^/]+/(.+)', u))
    if m:
        repo, path = m.group(1), m.group(2)
    else:
        m = re.match(r'([^./]+)\.github\.io/([^/]+)/(.+)', u)
        if not m:
            return None
        repo, path = m.group(1) + '/' + m.group(2), m.group(3)
    return (repo.lower(), re.sub(r'^docs/', '', path.split('?')[0]).lower())


def carry_over(plugins, prev):
    """GitHub search was cut short: keep the GitHub-found plugins it could not re-find this time, as published.

    Same filters as discovery (no hub repo / Lampa itself / forks / archived); each carried entry counts
    the runs it was not re-found ('carried') and is dropped after CARRY_MAX of them."""
    have, sigs = {p['id'] for p in plugins}, set()
    for p in plugins:
        have.update(key(m) for m in p.get('mirrors') or [])
        have.add(key(p['url']))
        sigs.add(file_sig(p))
        sigs.update(file_sig({'url': m}) for m in p.get('mirrors') or [])
    kept = []
    for p in prev['plugins']:
        repo = (p.get('repo') or '').lower()
        if (not p.get('found') or p['id'] in have or key(p['url']) in have or (file_sig(p) or 0) in sigs
                or repo == HUB_REPO or repo.split('/')[-1] in SKIP_REPOS or p.get('fork') or p.get('archived')
                or p.get('carried', 0) >= CARRY_MAX):
            continue
        kept.append(dict(p, carried=p.get('carried', 0) + 1))
    plugins.extend(kept)
    return len(kept)


# Fields shown only in the plugin detail window (showDetail/scanBlock in the hub): seed.json leaves them out and
# dist/details.json carries them, loaded by the client (withDetails) only when that window opens.
# catalog.json keeps them: it is the carry-over baseline and the public full catalog.
DETAIL_FIELDS = ['issues', 'owner_type', 'owner_followers', 'owner_repos', 'created', 'license', 'ldescr', 'rd', 'homepage']


def out_entry(p):
    """A plugin as published: no 'id' when it equals key(url). key() is a literal port of the client's keyOf()
    (checked by build/tests/test_key.py), so the client restores it with p.id = p.id || keyOf(p.url).
    Entries whose id differs from key(url) (e.g. the install url moved to GitHub/jsDelivr) keep their id."""
    return {k: v for k, v in p.items() if not (k == 'id' and v == key(p['url']))}


def publish(catalog):
    """The catalog as written to catalog.json: ids omitted where the client can derive them."""
    return dict(catalog, plugins=[out_entry(p) for p in catalog['plugins']])


def build_report(catalog, carried=0):
    """dist/build-report.json: what this run produced, for comparing runs without diffing the catalog."""
    ps = catalog['plugins']
    by_source, scan = {}, {'ok': 0, 'warn': 0, 'risk': 0}
    for p in ps:
        for s in p.get('sources') or []:
            by_source[s] = by_source.get(s, 0) + 1
        v = (p.get('scan') or {}).get('v')
        if v:
            scan[v] = scan.get(v, 0) + 1
    return dict(generated_at=catalog.get('generated_at'), hub_version=catalog.get('hub_version'), total=len(ps),
                by_source=dict(sorted(by_source.items())),
                alive=sum(1 for p in ps if (p.get('probe') or {}).get('http') == 200),
                search_gaps=list(SEARCH_GAPS), code_search=dict(SEARCH_STATS), carried=carried,
                ai_descr=dict(hits=sum(1 for p in ps if p.get('adescr')),
                              miss=sum(1 for p in ps if not p.get('descr') and not p.get('adescr'))),
                scan=scan, probe=dict(PROBE_STATS, gh_304=GH_STATS['304'], gh_200=GH_STATS['200'], cache_load=dict(CACHE_LOAD),
                                      **CACHE_SIZE))


def hub_version():
    """'<date>+<short commit sha>' of the build: GITHUB_SHA in CI, else the local checkout, else 'local'."""
    sha = (os.environ.get('GITHUB_SHA') or '')[:7]
    if not sha:
        try:
            sha = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=ROOT, capture_output=True, text=True,
                                 timeout=10).stdout.strip()
        except Exception:
            sha = ''
    return NOW + '+' + (sha or 'local')


def semver():
    """'1.<number of commits>': grows with every change to the repo, so the header shows a version that really moves."""
    try:
        n = subprocess.run(['git', 'rev-list', '--count', 'HEAD'], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
        return '1.' + n if n.isdigit() else '1.0'
    except Exception:
        return '1.0'


def bake(catalog):
    """Write dist/seed.json (compact catalog), dist/details.json and dist/lampa-hub.js pointing at both by content hash.

    The catalog is not inlined: Lampa loads plugins with a random ?reset=, so an inlined 2 MB catalog
    was downloaded on every Lampa start. seed.json?v=<hash> is fetched only when the hub is opened
    and is cached by the browser until the catalog changes; details.json?v=<hash> only when a plugin window opens."""
    tpl = open(os.path.join(ROOT, 'plugin', 'lampa-hub.src.js'), encoding='utf-8').read()
    details, plugins = {}, []
    for p in catalog['plugins']:
        d = {f: p[f] for f in DETAIL_FIELDS if f in p}
        if d:
            details[p['id']] = d
        plugins.append(out_entry({k: v for k, v in p.items() if k not in DETAIL_FIELDS}))
    seed = json.dumps(dict(catalog, plugins=plugins), ensure_ascii=False, separators=(',', ':'))
    det = json.dumps(details, ensure_ascii=False, separators=(',', ':'))
    open(os.path.join(ROOT, 'dist', 'seed.json'), 'w', encoding='utf-8').write(seed)
    open(os.path.join(ROOT, 'dist', 'details.json'), 'w', encoding='utf-8').write(det)
    ver = hashlib.sha1(seed.encode('utf-8')).hexdigest()[:12]
    js = tpl.replace("/*__SEED_URL__*/''", json.dumps('seed.json?v=' + ver), 1)
    js = js.replace("var HUB_VERSION = '1.0.0';", "var HUB_VERSION = %s;" % json.dumps(semver()), 1)
    assert js != tpl, 'SEED_URL placeholder not found'
    if "/*__DETAILS_URL__*/''" in js:
        js = js.replace("/*__DETAILS_URL__*/''", json.dumps('details.json?v=' + hashlib.sha1(det.encode('utf-8')).hexdigest()[:12]), 1)
    else:
        print('warning: DETAILS_URL placeholder not found in plugin/lampa-hub.src.js, details.json is not linked', file=sys.stderr)
    open(os.path.join(ROOT, 'dist', 'lampa-hub.js'), 'w', encoding='utf-8').write(js)
    return len(js), len(seed), len(det)


def rebake():
    """Fast path for a change that only touches the plugin code: take the live catalog, probe cache and report as they are,
    stamp the new hub_version and bake the new dist/lampa-hub.js (seconds instead of a full ~15 minute crawl)."""
    prev = previous_catalog()
    if not prev:
        sys.exit('rebake: the published catalog is unavailable, run a full build')
    dist = os.path.join(ROOT, 'dist')
    os.makedirs(dist, exist_ok=True)
    base = PUBLISHED.rsplit('/', 1)[0] + '/'
    for name in ('probe-cache.json', 'build-report.json'):
        st, _, data = get(base + name, timeout=120)
        if st != 200:
            sys.exit('rebake: %s unavailable (HTTP %s), run a full build' % (name, st))
        open(os.path.join(dist, name), 'wb').write(data)
    prev['hub_version'] = hub_version()
    rep = json.load(open(os.path.join(dist, 'build-report.json'), encoding='utf-8'))
    rep['hub_version'] = prev['hub_version']
    json.dump(rep, open(os.path.join(dist, 'build-report.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    json.dump(publish(prev), open(os.path.join(dist, 'catalog.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('rebaked from the published catalog (%d plugins); baked, bytes:' % len(prev['plugins']), bake(prev))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--rebake', action='store_true', help='only re-bake dist/lampa-hub.js from the published catalog (no crawl)')
    ap.add_argument('--no-github', action='store_true')
    ap.add_argument('--no-probe', action='store_true')
    ap.add_argument('--no-search', action='store_true', help='skip the GitHub code search for third-party hosted plugins')
    ap.add_argument('--allow-shrink', action='store_true', help='publish even if the catalog lost many plugins vs the published one')
    ap.add_argument('--full', action='store_true', help='ignore the previous probe cache: download and analyse every plugin again')
    ap.add_argument('--cache', metavar='PATH', help='previous probe-cache.json (path or URL; default: the one published next to catalog.json)')
    a = ap.parse_args()
    if a.rebake:
        return rebake()
    if a.full:
        print('probe cache: --full, every plugin is downloaded again')
        CACHE_LOAD.update(status='full')
    else:
        load_cache(a.cache or cache_url())
    load_search_seed()
    raw, report = collect()
    raw.append(dict(SELF))
    for r in report:
        print('source %-13s %4d  %s' % r)
    plugins = merge(raw)
    print('raw %d -> unique %d' % (len(raw), len(plugins)))
    if not a.no_github:
        found = github_discover({p['id'] for p in plugins})
        print('github candidates', len(found))
        plugins = merge(raw + found)
    donors = frozenset(p['id'] for p in plugins if p.get('descr'))  # only the stores describe plugins at this point (twin donors)
    if not a.no_probe:
        probe_all(plugins)
        print('alive', sum(1 for p in plugins if p.get('probe', {}).get('http') == 200), 'of', len(plugins))
    nstore, nser, nver = fold_copies(plugins)
    print('folded into mirrors: %d GitHub copies of store plugins%s, %d version / test copies in %d series -> %d plugins'
          % (nstore, '' if any(has_body(p) for p in plugins) else ' (no bodies: skipped)', nver, nser, len(plugins)))
    ext = load_ext_stores()
    if not a.no_github and not a.no_search:
        print('ext stores: +%d entries from new store files, %d cached' % (refresh_ext_stores(ext), len(ext['entries'])))
    nsrc, nsw = enrich(plugins, 0 if a.no_search else 40, donors, ext)
    print('github repos for', nsrc, 'plugins; install url moved to GitHub for', nsw)
    print('screenshots for', apply_screens(plugins, fetch_screens()), 'plugins')
    print('lampaguide features (ldescr) for %d of %d pages' % fetch_ldescr(plugins))
    prev = None if a.no_github else previous_catalog()  # without discovery there is nothing to compare or carry over
    carried = 0
    if SEARCH_GAPS and prev:
        print('github search incomplete (%d): %s' % (len(SEARCH_GAPS), '; '.join(SEARCH_GAPS[:5])))
        carried = carry_over(plugins, prev)
        print('kept from the published catalog:', carried, 'GitHub-found plugins')
    if prev and not a.allow_shrink and len(plugins) < SHRINK_LIMIT * len(prev['plugins']):
        sys.exit('refusing to publish: %d plugins vs %d in the published catalog (< %d%%); run with --allow-shrink if intended'
                 % (len(plugins), len(prev['plugins']), SHRINK_LIMIT * 100))
    catalog = dict(generated=NOW, generated_at=NOW_TS, hub_version=hub_version(), sources=[dict(name=n, url=u, count=c, via=v) for (n, c, v), (_, u, _) in zip(report, STORES)], plugins=plugins)
    os.makedirs(os.path.join(ROOT, 'dist'), exist_ok=True)
    n, nz = save_cache(os.path.join(ROOT, 'dist', 'probe-cache.json'), keep_probes=a.no_probe, keep_gh=a.no_github)
    CACHE_SIZE.update(cache_bytes=n, cache_gzip_bytes=nz)
    print('probe cache: dist/probe-cache.json %d bytes (%d gzipped); GitHub API %d not modified, %d downloaded; %d bodies downloaded again'
          % (n, nz, GH_STATS['304'], GH_STATS['200'], PROBE_STATS['refetched']))
    json.dump(publish(catalog), open(os.path.join(ROOT, 'dist', 'catalog.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    json.dump(build_report(catalog, carried), open(os.path.join(ROOT, 'dist', 'build-report.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    if os.path.exists(os.path.join(ROOT, 'plugin', 'lampa-hub.src.js')):
        print('baked dist/lampa-hub.js + dist/seed.json + dist/details.json, bytes:', bake(catalog))


if __name__ == '__main__':
    main()
