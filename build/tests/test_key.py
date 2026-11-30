"""build.py key() must equal keyOf() in plugin/lampa-hub.src.js (the reference) for every url.

Usage: python3 build/tests/test_key.py [catalog.json ...]   (default: dist/catalog.json)
Runs keyOf() from the plugin source in node over all urls + mirrors of the given catalogs and synthetic edge cases."""
import importlib.util, json, os, re, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location('build', os.path.join(ROOT, 'build', 'build.py'))
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)

SYNTHETIC = [
    'HTTPS://WWW.Example.COM/Path/Plugin.js/', 'https://x.com/a.js?v=1&reset=.3&a=%20b', 'https://x.com/a.js?Reset=1&B=2',
    'https://x.com/a.js?v', 'https://x.com/a.js?a=1&&b=2#frag', 'example.com/Path.js', 'https://cub.watch/cub.watch/p.js',
    'https://user:pw@Host:8080/p.js', '﻿ https://x.com/p.js \n', 'https://x.com/p.js?x=1+2&logged=1&email=a@b',
    '//bwa.to/plugins/online.js', 'https://x.com/p.js?_=1&cache=2&rnd=3&t=4&ver=5&version=6&origin=7', 'https://x.com///',
    'ftp://x.com/p.js?q=%D0%B0', 'https://x.com/p.js#a?b', 'https://x.com', 'not a url', 'https://www.www.x.com/p.js',
]

urls = list(SYNTHETIC)
cats = sys.argv[1:] or [os.path.join(ROOT, 'dist', 'catalog.json')]
for path in cats:
    for p in json.load(open(path, encoding='utf-8'))['plugins']:
        urls.append(p['url'])
        urls.extend(p.get('mirrors') or [])

src = open(os.path.join(ROOT, 'plugin', 'lampa-hub.src.js'), encoding='utf-8').read()
m = re.search(r'function keyOf\(url\) \{.*?\n    \}\n', src, re.S)
assert m, 'keyOf() not found in plugin/lampa-hub.src.js'
with tempfile.TemporaryDirectory() as tmp:
    inp = os.path.join(tmp, 'urls.json')
    json.dump(urls, open(inp, 'w', encoding='utf-8'), ensure_ascii=False)
    js = m.group(0) + "\nvar fs = require('fs');\nprocess.stdout.write(JSON.stringify(JSON.parse(fs.readFileSync(process.argv[2], 'utf8')).map(keyOf)));\n"
    jsf = os.path.join(tmp, 'k.js')
    open(jsf, 'w', encoding='utf-8').write(js)
    out = json.loads(subprocess.run(['node', jsf, inp], check=True, capture_output=True).stdout.decode('utf-8'))

diffs = [(u, j, build.key(u)) for u, j in zip(urls, out) if build.key(u) != j]
for u, j, py in diffs[:20]:
    print('DIFF %r\n  js %r\n  py %r' % (u, j, py))
print('urls checked: %d (synthetic %d), diffs: %d' % (len(urls), len(SYNTHETIC), len(diffs)))
sys.exit(1 if diffs else 0)
