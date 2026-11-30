"""bake() / publish() / build_report() on a given catalog into a temp ROOT (never dist/).

Usage: python3 build/tests/test_bake.py [catalog.json]   (default: dist/catalog.json)"""
import importlib.util, json, os, shutil, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location('build', os.path.join(ROOT, 'build', 'build.py'))
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)

cat = json.load(open(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 'dist', 'catalog.json'), encoding='utf-8'))
for p in cat['plugins']:
    p.setdefault('id', build.key(p['url']))
cat.update(generated_at=build.NOW_TS, hub_version=build.hub_version())
SIG = {'h': 'deadbeef', 'c': 'e6fe1a09a0e6401de14814b4c9a8ce2630354f93'}
cat['plugins'][0]['sig'] = SIG  # sig must reach the seed (client 'changed' event), not details
derivable = sum(1 for p in cat['plugins'] if p['id'] == build.key(p['url']))
src = open(os.path.join(ROOT, 'plugin', 'lampa-hub.src.js'), encoding='utf-8').read()

for with_ph in (True, False):
    tmp = tempfile.mkdtemp()
    try:
        os.makedirs(os.path.join(tmp, 'plugin'))
        os.makedirs(os.path.join(tmp, 'dist'))
        s = src.replace("/*__DETAILS_URL__*/''", "''")
        if with_ph:
            s = s.replace("var SEED = null,", "var DETAILS_URL_T = /*__DETAILS_URL__*/'';\n    var SEED = null,", 1)
        open(os.path.join(tmp, 'plugin', 'lampa-hub.src.js'), 'w', encoding='utf-8').write(s)
        build.ROOT = tmp
        sizes = build.bake(cat)
        seed = json.load(open(os.path.join(tmp, 'dist', 'seed.json'), encoding='utf-8'))
        det = json.load(open(os.path.join(tmp, 'dist', 'details.json'), encoding='utf-8'))
        js = open(os.path.join(tmp, 'dist', 'lampa-hub.js'), encoding='utf-8').read()
        no_id = sum(1 for p in seed['plugins'] if 'id' not in p)
        left = sum(1 for p in seed['plugins'] for f in build.DETAIL_FIELDS if f in p)
        ids = [p.get('id') or build.key(p['url']) for p in seed['plugins']]
        assert no_id == derivable, (no_id, derivable)
        assert left == 0, left
        assert set(det) <= set(ids), 'details keyed by unknown id'
        assert all(det[i] == {f: q[f] for f in build.DETAIL_FIELDS if f in q} for q in cat['plugins'] for i in [q['id']] if i in det)
        assert ('details.json?v=' in js) == with_ph and '/*__DETAILS_URL__*/' not in js
        assert seed['generated_at'] and seed['hub_version']
        assert seed['plugins'][0].get('sig') == SIG and all('sig' not in v for v in det.values())
        print('placeholder=%s bytes(js,seed,details)=%s plugins=%d without id=%d (derivable %d) details=%d entries, detail fields left in seed=%d'
              % (with_ph, sizes, len(seed['plugins']), no_id, derivable, len(det), left))
    finally:
        build.ROOT = ROOT
        shutil.rmtree(tmp)

pub = build.publish(cat)
assert sum(1 for p in pub['plugins'] if 'id' not in p) == derivable
rep = build.build_report(cat, 3)
assert set(rep) == {'generated_at', 'hub_version', 'total', 'by_source', 'alive', 'search_gaps', 'code_search', 'carried', 'ai_descr', 'scan', 'probe'}
print('build-report:', json.dumps(rep, ensure_ascii=False))
print('OK')
