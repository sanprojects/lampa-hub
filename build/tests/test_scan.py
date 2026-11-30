"""Regression set for scan() in build/build.py, plus an old-vs-new diff over downloaded plugin bodies.

Usage:
  python3 build/tests/test_scan.py
      run build/tests/scan_cases.json through scan(): every case must give its 'v' and 'f'.
  python3 build/tests/test_scan.py --diff OLD_BUILD_PY BODIES_DIR CATALOG_JSON
      scan every BODIES_DIR/<md5(id)>.js with the old and the new scan() (url taken from CATALOG_JSON)
      and print per rule: hits old / new / gained / lost, and the verdict totals."""
import hashlib, importlib.util, json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build = load(os.path.join(ROOT, 'build', 'build.py'), 'build')


def cases():
    bad = 0
    for c in json.load(open(os.path.join(ROOT, 'build', 'tests', 'scan_cases.json'), encoding='utf-8')):
        body = c['body'].replace('/*PAD*/', ' ' * c.get('pad', 0))
        r = build.scan(body, c['url'])
        ok = r['v'] == c['v'] and r['f'] == sorted(c['f'])
        bad += not ok
        print('%-4s %-52s v=%-4s f=%s%s' % ('ok' if ok else 'FAIL', c['name'], r['v'], ','.join(r['f']) or '-',
                                           '' if ok else '   expected v=%s f=%s' % (c['v'], ','.join(sorted(c['f'])) or '-')))
    print('%d cases, %d failed' % (sum(1 for _ in json.load(open(os.path.join(ROOT, 'build', 'tests', 'scan_cases.json')))), bad))
    return bad


def diff(old_py, dl, catalog):
    old = load(old_py, 'build_old')
    urls = {}
    for p in json.load(open(catalog, encoding='utf-8'))['plugins']:
        pid = p.get('id') or build.key(p['url'])
        urls[hashlib.md5(pid.encode('utf-8')).hexdigest() + '.js'] = p['url']
    rules = {}
    verdict = {}
    n = 0
    for f in sorted(os.listdir(dl)):
        if f not in urls:
            continue
        txt = open(os.path.join(dl, f), 'rb').read().decode('utf-8', 'replace')
        a, b = old.scan(txt, urls[f]), build.scan(txt, urls[f])
        n += 1
        for code in set(a['f']) | set(b['f']):
            r = rules.setdefault(code, [0, 0, 0, 0])
            r[0] += code in a['f']
            r[1] += code in b['f']
            r[2] += code in b['f'] and code not in a['f']
            r[3] += code in a['f'] and code not in b['f']
        verdict[(a['v'], b['v'])] = verdict.get((a['v'], b['v']), 0) + 1
    print('bodies scanned: %d (of %d files in %s)' % (n, len(os.listdir(dl)), dl))
    print('%-9s %5s %5s %7s %5s' % ('rule', 'old', 'new', 'gained', 'lost'))
    for code in sorted(rules):
        print('%-9s %5d %5d %7d %5d' % tuple([code] + rules[code]))
    tot = lambda i: {v: sum(c for k, c in verdict.items() if k[i] == v) for v in ('ok', 'warn', 'risk')}
    print('verdict old:', tot(0))
    print('verdict new:', tot(1))
    print('old -> new:', ', '.join('%s->%s %d' % (k[0], k[1], c) for k, c in sorted(verdict.items()) if k[0] != k[1]) or 'no changes')


if __name__ == '__main__':
    if sys.argv[1:2] == ['--diff']:
        diff(*sys.argv[2:5])
    else:
        sys.exit(1 if cases() else 0)
