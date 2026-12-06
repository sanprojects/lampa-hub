"""Code search pages kept in the probe cache (code_search / SRCH_* in build.py), offline: gh_api is a fake.

Checks: the first 429 stops code search at once (no waiting); the pages fetched are cached; the next build fetches the
never-fetched pages first, then the stalest; a page neither fetched nor cached is a search gap, a cached one is not;
a page past SEARCH_STALE_DAYS no longer counts (younger ones stand in for pages the token could not fetch); the committed
seed fills pages the cache lacks, the newer copy of a page wins; pages of queries that are gone are dropped from the cache.

Usage: python3 -I build/tests/test_search_cache.py"""
import importlib.util, json, os, sys, tempfile, time, types, urllib.error, urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix='lampa-hub-search-')
fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    fails += not ok
    print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, '' if ok else ': got %r, want %r' % (got, want)))


TOTAL = {'qa': 250, 'qb': 50}  # qa: 3 pages, qb: 1 page


def build(calls_ok, cache=None, total=None, queries=('qa', 'qb')):
    """One build's code search with a fake API that answers calls_ok requests, then 429. -> (B, want, asked pages)."""
    spec = importlib.util.spec_from_file_location('build', os.path.join(ROOT, 'build', 'build.py'))
    B = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(B)
    B.time = types.SimpleNamespace(time=time.time, sleep=lambda s: None)  # no 8 s spacing in a test
    B.CODE_QUERIES = list(queries)
    tot, asked = dict(TOTAL, **(total or {})), []

    def gh_api(path):
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
        q, pg = qs['q'][0].replace(' language:JavaScript', ''), int(qs['page'][0])
        if len(asked) >= calls_ok:
            raise urllib.error.HTTPError(path, 429, 'Too Many Requests', {}, None)
        asked.append((q, pg))
        n = min(100, max(0, tot[q] - (pg - 1) * 100))
        return {'total_count': tot[q], 'items': [{'repository': {'full_name': 'u/%s%d' % (q, pg), 'fork': i == 1}, 'path': 'p%d.js' % i}
                                                 for i in range(min(n, 3))]}
    B.gh_api = gh_api
    if cache:
        B.load_cache(cache)
    want = {}
    t0 = time.time()
    B.code_search(want)
    B.ELAPSED = time.time() - t0
    B.save_cache(os.path.join(TMP, 'c.json'))
    return B, want, asked


B1, w1, a1 = build(2)
check('build 1: page 1 of every query before deeper pages; stops at the first 429', a1, [('qa', 1), ('qb', 1)])
check('build 1: no waiting on 429', B1.ELAPSED < 5, True)
check('build 1: gaps = pages neither fetched nor cached', sorted(B1.SEARCH_GAPS),
      ["code 'qa': pages 2,3 neither fetched nor cached"])
check('build 1: hits of fetched pages, forks dropped', {k: sorted(v) for k, v in w1.items()},
      {'u/qa1': ['p0.js', 'p2.js'], 'u/qb1': ['p0.js', 'p2.js']})
check('build 1: stats', (B1.SEARCH_STATS['fresh'], B1.SEARCH_STATS['cached'], 'HTTP 429' in B1.SEARCH_STATS['stopped']), (2, 0, True))
c1 = json.load(open(os.path.join(TMP, 'c.json')))['search']
check('build 1: fetched pages cached', sorted(c1), ['qa|1', 'qb|1'])

B2, w2, a2 = build(2, os.path.join(TMP, 'c.json'))
check('build 2: never-fetched pages first', a2, [('qa', 2), ('qa', 3)])
check('build 2: no gaps, cached pages fill in', B2.SEARCH_GAPS, [])
check('build 2: all hits', sorted(w2), ['u/qa1', 'u/qa2', 'u/qa3', 'u/qb1'])
check('build 2: stats', (B2.SEARCH_STATS['fresh'], B2.SEARCH_STATS['cached']), (2, 2))

# every page cached now: the stalest goes first (qa|1, qa|2 from build 1)
B3, w3, a3 = build(1, os.path.join(TMP, 'c.json'))
check('build 3: stalest page first (page 1 of a query before its deeper pages)', a3[0] in (('qa', 1), ('qb', 1)), True)

# a page past SEARCH_STALE_DAYS is not a stand-in any more
c = json.load(open(os.path.join(TMP, 'c.json')))
c['search']['qb|1']['t'] -= 70 * 86400
json.dump(c, open(os.path.join(TMP, 'old.json'), 'w'))
B4, w4, a4 = build(0, os.path.join(TMP, 'old.json'))
check('ttl: an expired page is a gap', B4.SEARCH_GAPS, ["code 'qb': pages 1 neither fetched nor cached"])
check('ttl: expired page dropped from the saved cache', 'qb|1' in json.load(open(os.path.join(TMP, 'c.json')))['search'], False)

# a query that grew: its new pages are asked for right after page 1
B5, w5, a5 = build(3, os.path.join(TMP, 'old.json'), total={'qb': 150}, queries=('qb',))
check('grown query: new page 2 right after page 1', a5, [('qb', 1), ('qb', 2)])
check('queries removed from CODE_QUERIES are dropped', sorted(json.load(open(os.path.join(TMP, 'c.json')))['search']), ['qb|1', 'qb|2'])

# no token: cache only, no requests
B6, w6, a6 = build(0, os.path.join(TMP, 'c.json'), queries=('qb',))
B6.SEARCH_GAPS.clear()
w6 = {}
B6.code_search(w6, fetch=False)
check('no token: hits from the cache, no gaps', (sorted(w6), B6.SEARCH_GAPS), (['u/qb1', 'u/qb2'], []))

# a hit of a broken type in the cache is dropped, not a crash
c = json.load(open(os.path.join(TMP, 'c.json')))
c['search']['qb|1']['h'].append([None, 0, 5])
json.dump(c, open(os.path.join(TMP, 'bad.json'), 'w'))
Bb, wb, ab = build(0, os.path.join(TMP, 'bad.json'))
check('malformed page ignored, the rest used', ('qb|1' in Bb.SRCH_PREV, 'qb|2' in Bb.SRCH_PREV), (False, True))


# a page between SEARCH_TTL_DAYS and SEARCH_STALE_DAYS still stands in (the Actions token never gets its own pages)
build(1, queries=('qb',))  # writes c.json with qb|1
c = json.load(open(os.path.join(TMP, 'c.json')))
c['search']['qb|1']['t'] -= 30 * 86400
json.dump(c, open(os.path.join(TMP, 'mid.json'), 'w'))
Bm, wm, am = build(0, os.path.join(TMP, 'mid.json'), queries=('qb',))
check('stale page (30 days) still stands in, no gap', (sorted(wm), Bm.SEARCH_GAPS), (['u/qb1'], []))

# the committed seed fills a page the cache lacks; a newer cached page is kept over an older seed page
import gzip
now = int(time.time())
seed = {'qb|1': {'t': now - 5 * 86400, 'n': 50, 'h': [['u/seeded', 0, 'a.js']]}, 'qb|2': {'t': now - 90 * 86400, 'n': 50, 'h': [['u/old', 0, 'a.js']]}}
with gzip.open(os.path.join(TMP, 'seed.json.gz'), 'wt', encoding='utf-8') as f:
    json.dump(seed, f)
Bs = build(0, None, queries=('qb',))[0]
Bs.SEARCH_SEED = os.path.join(TMP, 'seed.json.gz')
Bs.SRCH_PREV.clear()
Bs.SRCH_PREV['qb|2'] = {'t': now - 1 * 86400, 'n': 50, 'h': [['u/cached', 0, 'a.js']]}
check('seed: only the page newer than the cache joins', Bs.load_search_seed(), 1)
check('seed: page missing from the cache comes from the seed', Bs.SRCH_PREV['qb|1']['h'][0][0], 'u/seeded')
check('seed: newer cached page kept over an older seed page', Bs.SRCH_PREV['qb|2']['h'][0][0], 'u/cached')

print('%d failed' % fails)
sys.exit(1 if fails else 0)
