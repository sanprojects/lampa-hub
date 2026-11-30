"""Incremental builds (dist/probe-cache.json) offline: a local HTTP server with ETags serves saved plugin bodies, and the
probe -> fold -> enrich part of build.py runs on them twice or more, each time in a fresh copy of the module.

Checks: an unchanged second run downloads no body and gives the very same plugins; one changed body is the only download;
a missing / corrupt cache or one written by another LOGIC_V means a full build; twins and store copies match a full run;
a stale entry is downloaded again; GitHub API answers are asked for with If-None-Match. Prints the cache size.

Usage: python3 -I build/tests/test_incremental.py [catalog.json] [bodies dir ...]
Scripts are data only: they are served and read as text, never executed."""
import copy, gzip, hashlib, http.server, importlib.util, json, os, sys, tempfile, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CATALOG = sys.argv[1] if len(sys.argv) > 1 else '/private/tmp/claude-502/base/catalog.json'
DIRS = sys.argv[2:] or ['/private/tmp/claude-502/desc-research/script/dl', '/private/tmp/claude-502/desc-research/script/dl2']
TMP = tempfile.mkdtemp(prefix='lampa-hub-incr-')

fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    fails += not ok
    print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, '' if ok else ': got %r, want %r' % (got, want)))


# ---------------------------------------------------------------- local server: path -> body, ETag = hash of the body
FILES = {}       # '/<n>.js' or '/api/...' -> bytes
SERVED = []      # paths answered with 200 (a body was sent)
FAILING = set()  # paths that answer 503 to every request that is not a matching If-None-Match (304 still works)
LOCK = threading.Lock()


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = FILES.get(self.path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        tag = '"%s"' % hashlib.sha1(body).hexdigest()[:16]
        if self.headers.get('If-None-Match') == tag:
            self.send_response(304)
            self.send_header('ETag', tag)
            self.end_headers()
            return
        if self.path in FAILING:
            self.send_response(503)
            self.end_headers()
            return
        with LOCK:
            SERVED.append(self.path)
        self.send_response(200)
        self.send_header('ETag', tag)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


http.server.ThreadingHTTPServer.request_queue_size = 256  # the build probes with 24 threads
srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
srv.handle_error = lambda *a: None  # a client that stops reading at its size limit resets the connection: not an error here
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = 'http://127.0.0.1:%d' % srv.server_address[1]

# ---------------------------------------------------------------- fixture: catalog plugins with a saved body
cat = json.load(open(CATALOG, encoding='utf-8'))
FIX = []
for p in cat['plugins']:
    fn = hashlib.md5(p['id'].encode('utf-8')).hexdigest() + '.js'
    src = next((os.path.join(d, fn) for d in DIRS if os.path.exists(os.path.join(d, fn))), None)
    if not src:
        continue
    path = '/%d.js' % len(FIX)
    FILES[path] = open(src, 'rb').read()
    q = {k: p[k] for k in ('id', 'name', 'author', 'version', 'descr', 'group', 'sources') if p.get(k) is not None}
    q['url'] = BASE + path
    if p['sources'] == ['github']:
        q.pop('descr', None)
        q.update(found=True, group='Найдено в GitHub')
    FIX.append(q)
assert len(FIX) > 50, 'too few saved bodies in %s' % DIRS
ALL = FIX
FIX = FIX[::4]  # the case runs use every 4th plugin (store and GitHub ones alike); the size run uses ALL


_MEMO = {}


def _memo(k, f):
    def g(body, *a):
        key = (k, hash(body), len(body), a)
        if key not in _MEMO:
            _MEMO[key] = f(body, *a)
        return _MEMO[key]
    return g


def load():
    spec = importlib.util.spec_from_file_location('build', os.path.join(ROOT, 'build', 'build.py'))
    B = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(B)
    B.load_ai_descr = lambda: {}
    B.gh_token = lambda: None
    B.time.sleep = lambda s: None
    for k, f in list(B.DERIVE.items()):  # pure functions of the body: computed once for all the runs of this test
        B.DERIVE[k] = (_memo(k, f[0]), f[1]) if isinstance(f, tuple) else _memo(k, f)
    return B


# a store plugin S, a whitespace copy G found on GitHub (folds into S) and a near copy T (twin of S): S is a saved body
# that describes itself nowhere (no manifest / label / top comment), with a marker so no other plugin has the same body
_B = load()
X = next(b for b in (FILES[q['url'][len(BASE):]] for q in ALL) if 3000 < len(b) < 8000 and b'Lampa' in b
         and not _B.script_info(b.decode('utf-8', 'replace'), 'tweakt', False)[0]) + b'\n// lampa-hub test marker\n'
T1 = X + b'\n// my own tweak\nvar mine = 1;\n'
FILES['/s.js'], FILES['/g.js'], FILES['/t.js'] = X, X.replace(b';', b'; ', 50), T1
TESTS = [dict(id='test/s.js', name='StoreS', url=BASE + '/s.js', sources=['lampaplugins'], group='Интерфейс',
             descr='Store description of the S plugin, long enough to be a donor'),
        dict(id='test/g.js', name='copyg', url=BASE + '/g.js', sources=['github'], group='Найдено в GitHub', found=True),
        dict(id='test/t.js', name='tweakt', url=BASE + '/t.js', sources=['github'], group='Найдено в GitHub', found=True),
        dict(id='test/dead.js', name='dead', url=BASE + '/dead.js', sources=['bylampa'], group='Разное')]
ALL, FIX = ALL + TESTS, FIX + TESTS
N = len(FIX)


def run(cache=None, now=None, fix=None, out='cache.json', between=None):
    """One build of the fixture in a fresh module -> (plugins as JSON, module, bodies served).
    between(): called after the probes, before fold / enrich (a body that changes during the build)."""
    B = load()
    if now:
        B.NOW = now
    if cache:
        B.load_cache(cache)
    plugins = copy.deepcopy(fix or FIX)
    donors = frozenset(p['id'] for p in plugins if p.get('descr'))
    del SERVED[:]
    B.probe_all(plugins)
    if between:
        between()
    B.fold_copies(plugins)
    B.enrich(plugins, 0, donors, {'entries': {}})
    n, nz = B.save_cache(os.path.join(TMP, out))
    B.CACHE_SIZE.update(cache_bytes=n, cache_gzip_bytes=nz)
    return json.dumps(sorted(plugins, key=lambda p: p['id']), ensure_ascii=False, sort_keys=True), B, len(SERVED)


def by_id(js):
    return {p['id']: p for p in json.loads(js)}


# size and speed on every saved body
t0 = time.time()
_, Ba, na = run(fix=ALL, out='all.json')
t1 = time.time()
_, Bb, nb = run(os.path.join(TMP, 'all.json'), fix=ALL, out='all2.json')
t2 = time.time()
check('all bodies: second run downloads none', (na, nb), (len(ALL) - 1, 0))
raw = open(os.path.join(TMP, 'all.json'), 'rb').read()
print('cache for %d plugins: %d bytes, %d gzipped (%.0f bytes/plugin gzipped); full run %.1fs, cached run %.1fs'
      % (len(ALL), len(raw), len(gzip.compress(raw)), len(gzip.compress(raw)) / len(ALL), t1 - t0, t2 - t1))

# (a) unchanged second run
full, B1, n1 = run()
P = by_id(full)
check('full run: every live body downloaded', n1, N - 1)
check('full run: counters', B1.PROBE_STATS, {'fresh': N - 1, 'cached': 0, 'failed': 1, 'refetched': 0, 'refetch_failed': 0})
check('store copy folded into S (mirror)', (BASE + '/g.js' in P['test/s.js'].get('mirrors', []), 'test/g.js' in P), (True, False))
check('twin T described from S', (P['test/t.js'].get('dsrc'), P['test/t.js'].get('descr_from')), ('twin', 'test/s.js'))
cache1 = os.path.join(TMP, 'cache.json')

second, B2, n2 = run(cache1, out='cache2.json')
check('(a) second run downloads no body', n2, 0)
check('(a) second run: counters', B2.PROBE_STATS, {'fresh': 0, 'cached': N - 1, 'failed': 1, 'refetched': 0, 'refetch_failed': 0})
check('(a) second run: same plugins', second == full, True)
check('(a) second run: same cache content', json.load(open(os.path.join(TMP, 'cache2.json')))['probes'], json.load(open(cache1))['probes'])

# (b) one changed body
victim = next(q for q in FIX if q['sources'] == ['github'] and q['id'].startswith('test/') is False)
vp = victim['url'][len(BASE):]
orig = FILES[vp]
FILES[vp] = orig + b'\n/* Lampa.Noty.show("changed") */\n'
inc, B3, n3 = run(os.path.join(TMP, 'cache2.json'), out='cache3.json')
# downloads: the changed body + unchanged bodies its new twin pairs need (pairs that passed the sketch prefilter)
check('(b) one changed body: only it is fresh', (B3.PROBE_STATS['fresh'], B3.PROBE_STATS['cached'], n3 - B3.PROBE_STATS['refetched']), (1, N - 2, 1))
print('     (b) bodies fetched again for new twin pairs: %d' % B3.PROBE_STATS['refetched'])
ref, _, _ = run(out='ref.json')
check('(b) incremental == full run on the changed bodies', inc == ref, True)

# (d) the twin recipient changes: the pair is new, the unchanged donor body is fetched again for the exact Jaccard
FILES['/t.js'] = X + b'\n// another tweak\nvar mine = 2;\n'
inc, B4, n4 = run(os.path.join(TMP, 'cache3.json'), out='cache4.json')
s4 = list(SERVED)
ref, _, _ = run(out='ref.json')
check('(d) changed twin: twins / store copies as in a full run', inc == ref, True)
check('(d) changed twin: T downloaded, S among the bodies fetched again', (B4.PROBE_STATS['fresh'], n4 - B4.PROBE_STATS['refetched'],
      '/s.js' in s4), (1, 1, True))
check('(d) changed twin: still the twin of S', by_id(inc)['test/t.js'].get('descr_from'), 'test/s.js')
c4 = os.path.join(TMP, 'cache4.json')

# a renamed plugin: a value that depends on the name (script_info) is made again from a fresh download
fix = copy.deepcopy(FIX)
ren = next(q for q in fix if q['sources'] != ['github'] and not q['id'].startswith('test/'))
ren['name'] = ren['name'] + ' renamed'
inc, B5, n5 = run(c4, fix=fix, out='cache5.json')
ref, _, _ = run(fix=fix, out='ref.json')
check('renamed plugin: same as a full run', inc == ref, True)
check('renamed plugin: one body fetched again', (n5, B5.PROBE_STATS['refetched']), (1, 1))

# stale entries: after STALE_DAYS + jitter every body is downloaded again
later = '2099-01-01'
inc, B6, n6 = run(c4, now=later, out='cache6.json')
ref, _, _ = run(now=later, out='ref.json')
check('stale: every body downloaded again', n6, N - 1)
check('stale: same as a full run', inc == ref, True)

# (c) missing / corrupt / other build.py -> full build, never a failure
FILES['/t.js'], FILES[vp] = T1, orig  # the bodies of the first full run again
bad = os.path.join(TMP, 'bad.json')
open(bad, 'w').write('{"v": 1, "probes": [1, 2')
for name, src in (('missing', os.path.join(TMP, 'nope.json')), ('corrupt', bad)):
    inc, B7, n7 = run(src, out='c7.json')
    check('(c) %s cache: full build' % name, (n7, B7.PROBE_STATS['fresh'], inc == full), (N - 1, N - 1, True))
d = json.load(open(c4))
d['logic'] = 'other'
d['gh'] = {'/repos/o/r': {'e': '"x"', 'd': {'full_name': 'o/r'}}}
other = os.path.join(TMP, 'other.json')
json.dump(d, open(other, 'w'))
Bo = load()
check('(c) cache of another LOGIC_V: probes dropped, GitHub answers kept', (Bo.load_cache(other), len(Bo.CACHE_PREV), list(Bo.GH_PREV)),
      (False, 0, ['/repos/o/r']))
inc, B8, n8 = run(other, out='c8.json')
check('(c) cache of another LOGIC_V: full build', (n8, inc == full), (N - 1, True))
d['probes'] = {BASE + '/s.js': {'f': 7}}  # wrong field type: entry ignored
d['logic'] = Bo.logic_key()
json.dump(d, open(other, 'w'))
Bo = load()
Bo.load_cache(other)
check('(c) malformed entry ignored', len(Bo.CACHE_PREV), 0)
check('(c) load status kept for the report', Bo.CACHE_LOAD['status'], 'ok')
d['gh_v'] = 'other'  # written by another gh_slim(): the slimmed answers may lack fields, so they are asked for again
json.dump(d, open(other, 'w'))
Bo = load()
check('(c) cache of another gh_slim(): GitHub answers dropped', (Bo.load_cache(other), len(Bo.GH_PREV)), (True, 0))
Bo = load()
Bo.load_cache(os.path.join(TMP, 'nope.json'))
Bc = load()
Bc.load_cache(bad)
check('(c) load status: missing / corrupt', (Bo.CACHE_LOAD['status'], Bc.CACHE_LOAD['status']), ('missing', 'corrupt'))

# refetch fails (304 on the probe, then 503 / no answer when the body is needed again): no crash, the plugin is
# treated as one without a body for this build, and nothing made from the missing body reaches the cache
c1 = os.path.join(TMP, 'cache.json')
fix = copy.deepcopy(FIX)
ren = next(q for q in fix if q['sources'] != ['github'] and not q['id'].startswith('test/'))
ren['name'] = ren['name'] + ' renamed'
rp = ren['url'][len(BASE):]
FAILING.add(rp)
try:
    inc, Bf, nf = run(c1, fix=fix, out='cf.json')
    err = None
except Exception as e:
    err = '%s: %s' % (type(e).__name__, e)
FAILING.discard(rp)
check('refetch fails (renamed plugin, si needed again): no crash', err, None)
if not err:
    check('refetch fails: counted, retried, no body downloaded', (Bf.PROBE_STATS['refetch_failed'], Bf.PROBE_STATS['refetched'], nf), (1, 0, 0))
    pf = by_id(inc)[ren['id']]
    check('refetch fails: plugin kept, cached scan kept', (pf['name'], pf.get('scan') == P[ren['id']].get('scan')), (ren['name'], True))
    cf = json.load(open(os.path.join(TMP, 'cf.json')))
    check('refetch fails: the cache entry stays valid (ok, no _gone)', (cf['probes'][ren['url']]['d'].get('ok'),
          '_gone' in cf['probes'][ren['url']]['d']), (True, False))
    inc2, Bf2, nf2 = run(os.path.join(TMP, 'cf.json'), fix=fix, out='cf2.json')
    ref, _, _ = run(fix=fix, out='ref.json')
    check('refetch fails: the next build (host back) == full run', (inc2 == ref, Bf2.PROBE_STATS['refetched']), (True, 1))

# twin pair needs the donor body again and its host fails: no crash, no 0.0 Jaccard written for the pair
FILES['/t.js'] = X + b'\n// a third tweak\nvar mine = 3;\n'  # new recipient body -> new pair; S answers 304, its body is needed
FAILING.add('/s.js')
try:
    inc, Bt, nt = run(c1, out='ct.json')
    err = None
except Exception as e:
    err = '%s: %s' % (type(e).__name__, e)
FAILING.discard('/s.js')
check('twin donor refetch fails: no crash', err, None)
if not err:
    ct = json.load(open(os.path.join(TMP, 'ct.json')))
    check('twin donor refetch fails: no twin, no pair cached as 0', (by_id(inc)['test/t.js'].get('dsrc'), 0.0 in ct['pairs'].values()),
          (None, False))
    inc2, Bt2, _ = run(os.path.join(TMP, 'ct.json'), out='ct2.json')
    ref, _, _ = run(out='ref.json')
    check('twin donor back: twin found again, == full run', (by_id(inc2)['test/t.js'].get('descr_from'), inc2 == ref), ('test/s.js', True))

# store copy refetch fails for both sides with no cached nb: never folded under a None key
Bn = load()
dead = 'http://127.0.0.1:9/'
ps = [dict(id='n/store.js', url=dead + 'a.js', name='a', sources=['lampaplugins']),
      dict(id='n/gh.js', url=dead + 'b.js', name='b', sources=['github'])]
for q in ps:
    Bn.PROBED[q['id']] = q['url']
    Bn.DERIVED[q['id']] = {'ok': True, 'js': True}
check('nb refetch fails: nothing folded', (Bn.fold_copies(ps), [q['id'] for q in ps]), ((0, 0, 0), ['n/store.js', 'n/gh.js']))

# a body that changes during the build: values made from the new body come with the new body's sig
FILES['/t.js'] = T1
fix = copy.deepcopy(FIX)
ren = next(q for q in fix if q['sources'] != ['github'] and not q['id'].startswith('test/') and q['url'] != BASE + vp)
ren['name'] = ren['name'] + ' renamed'
rp = ren['url'][len(BASE):]
ro = FILES[rp]
# the new body has another header comment (about) and another external host (scan)
new = b'/* Changed during the build: a new header comment */\n' + ro + b'\nvar changed = "https://changed-host.example/x.js";\n'


def swap():
    FILES[rp] = new


inc, Bs, ns = run(c1, fix=fix, out='cs.json', between=swap)
FILES[rp] = ro
pc = by_id(inc)[ren['id']]
check('changed during the build: sig of the new body', (Bs.PROBE_STATS['refetched'], (pc.get('sig') or {}).get('h'), pc['probe']['size']),
      (1, Bs.body_sig(new), len(new)))
# scan / about were put on the plugin from the cached old body before refetch saw the change: made again from the new one
FILES[rp] = new
ref = by_id(run(c1, fix=fix, out='cs-ref.json')[0])[ren['id']]
FILES[rp] = ro
check('changed during the build: scan / about / sig as a run that saw the new body from the start',
      [pc.get(k) for k in ('scan', 'about', 'sig')], [ref.get(k) for k in ('scan', 'about', 'sig')])
check('changed during the build: scan / about differ from the old body', ref.get('scan') != P[ren["id"]].get('scan')
      and ref.get('about') != P[ren["id"]].get('about'), True)

# GitHub API: ETag kept in the cache, the next build asks with If-None-Match and reuses a 304
FILES['/api/repos/o/r'] = json.dumps({'full_name': 'o/r', 'name': 'r', 'stargazers_count': 5, 'owner': {'login': 'o', 'id': 1},
                                      'license': {'spdx_id': 'MIT', 'name': 'MIT'}, 'size': 999, 'description': 'd'}).encode()
FILES['/api/repos/o/r/readme'] = json.dumps({'path': 'README.md', 'content': 'IyBIaQpUZXh0Cg==', 'sha': 'x'}).encode()


def gh_run(cache=None):
    B = load()
    real = B.get
    B.get = lambda url, *a, **k: real(url.replace('https://api.github.com', BASE + '/api'), *a, **k)
    if cache:
        B.load_cache(cache)
    del SERVED[:]
    out = (B.gh_cached('/repos/o/r'), B.gh_cached('/repos/o/r/readme'), B.gh_cached('/search/code?q=x'))
    B.save_cache(os.path.join(TMP, 'gh.json'))
    return out, B, list(SERVED)


g1, Bg1, s1 = gh_run()
g2, Bg2, s2 = gh_run(os.path.join(TMP, 'gh.json'))
check('gh: first build downloads both', (Bg1.GH_STATS, len(s1)), ({'304': 0, '200': 2}, 2))
check('gh: slimmed answer', g1[0], {'full_name': 'o/r', 'name': 'r', 'stargazers_count': 5, 'owner': {'login': 'o'},
                                    'license': {'spdx_id': 'MIT'}, 'description': 'd'})
check('gh: README text kept', g1[1], {'path': 'README.md', 'md': '# Hi\nText\n'})
check('gh: search / errors are not cached', ('/search/code?q=x' in json.load(open(os.path.join(TMP, 'gh.json')))['gh'], g1[2].get('_err')),
      (False, 404))
check('gh: second build gets 304 and the same data', (Bg2.GH_STATS, len(s2), g2[:2] == g1[:2]), ({'304': 2, '200': 0}, 0, True))
check('gh: enrich_repo reads the cached README', (lambda B: (B.enrich_repo('o/r') or {}).get('_md'))(Bg2), '# Hi\nText\n')

srv.shutdown()
print('%d failed' % fails)
sys.exit(1 if fails else 0)
