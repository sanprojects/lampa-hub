"""Catalog sig.h: build.py sig_hash() must equal the client's FNV-1a for the same script text.

Usage: python3 build/tests/test_sig.py [body.js ...]   (default: synthetic cases only)
The JS side is fnv1a() from plugin/lampa-hub.src.js when it is there, else the ES5 reference below (the contract)."""
import importlib.util, json, os, re, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location('build', os.path.join(ROOT, 'build', 'build.py'))
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)

REFERENCE = r"""
function fnv1a(s) {
    var b = unescape(encodeURIComponent(String(s).replace(/\r/g, '').trim())), h = 0x811c9dc5, i;
    for (i = 0; i < b.length; i++) {
        h ^= b.charCodeAt(i);
        h = (h + (h << 1) + (h << 4) + (h << 7) + (h << 8) + (h << 24)) >>> 0;
    }
    return ('0000000' + h.toString(16)).slice(-8);
}
"""

SYNTHETIC = ['', 'a', 'foobar', '\ufeff(function(){})();\r\n', 'line1\r\nline2\r\n\r\n', '  \u00a0Lampa.Noty.show("Привет, мир");\u3000 ',
             'emoji \U0001F600 and \u2028 sep', 'var s = "\\r";\r']

src = open(os.path.join(ROOT, 'plugin', 'lampa-hub.src.js'), encoding='utf-8').read()
m = re.search(r'\n( *)function fnv1a\(\w+\) \{.*?\n\1\}\n', src, re.S)
js_fn, which = (m.group(0), 'plugin/lampa-hub.src.js fnv1a()') if m else (REFERENCE, 'contract reference')

texts = list(SYNTHETIC)
for f in sys.argv[1:]:
    texts.append(open(f, 'rb').read().decode('utf-8'))

with tempfile.TemporaryDirectory() as tmp:
    inp = os.path.join(tmp, 'in.json')
    json.dump(texts, open(inp, 'w', encoding='utf-8'))
    prog = js_fn + "\nvar t = JSON.parse(require('fs').readFileSync(%s, 'utf8'));\nconsole.log(JSON.stringify(t.map(fnv1a)));\n" % json.dumps(inp)
    js = json.loads(subprocess.run(['node', '-e', prog], capture_output=True, text=True, check=True).stdout)

py = [build.sig_hash(t) for t in texts]
bad = [(i, a, b) for i, (a, b) in enumerate(zip(py, js)) if a != b]
for i, (a, b) in enumerate(zip(py, js)):
    print('%-4s py=%s js=%s  %s' % ('ok' if a == b else 'DIFF', a, b, (sys.argv[1:] + [''])[i - len(SYNTHETIC)] if i >= len(SYNTHETIC) else repr(texts[i][:40])))
print('JS side: %s; %d texts, %d diffs' % (which, len(texts), len(bad)))
assert build.sig_hash('') == '811c9dc5' and build.sig_hash('a') == 'e40c292c' and build.sig_hash('foobar') == 'bf9cf968'  # FNV-1a test vectors
sys.exit(1 if bad else 0)
