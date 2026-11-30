"""Plain-text rendering of the plugin window (mdBlocks / mdInline of plugin/lampa-hub.src.js, run in node with a tiny DOM stub):
list depth is relative to the list's own indent, plain text keeps '*', '__', '<tag>' and link urls, and <script> lines are not cut.
With a catalog.json it also counts plain list items drawn nested without a parent item (must be 0).

Usage: python3 -I build/tests/test_md.py [catalog.json]"""
import json, os, re, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
src = open(os.path.join(ROOT, 'plugin', 'lampa-hub.src.js'), encoding='utf-8').read()


def fn(name):
    m = re.search(r'\n( *)function %s\(.*?\n\1\}\n' % name, src, re.S)
    assert m, name + ' not found in plugin/lampa-hub.src.js'
    return m.group(0)


STUB = r"""
function N(tag, txt) { this.tag = tag; this.kids = []; this.txt = txt; }
N.prototype.appendChild = function (c) { if (c.tag === '#frag') this.kids = this.kids.concat(c.kids); else this.kids.push(c); return c; };
var document = { createDocumentFragment: function () { return new N('#frag'); }, createTextNode: function (t) { return new N('#t', t); } };
function el(tag, cls, text) { var n = new N(tag + (cls ? '.' + cls : '')); if (text != null) n.kids.push(new N('#t', text)); return n; }
function show(n) { return n.tag === '#t' ? n.txt : '<' + n.tag + '>' + n.kids.map(show).join('') + '</>'; }
"""

CASES = [
    ('inline *.js stays text', ['inline', 'Templates: *.js and *.css'], 'Templates: *.js and *.css'),
    ('inline link keeps its url', ['inline', 'Docs: [wiki](https://x/y)'], 'Docs: <span.hub-md__a>wiki</> (https://x/y)'),
    ('inline __init__ stays text', ['inline', 'call __init__ and __exit__'], 'call __init__ and __exit__'),
    ('inline <id> stays text', ['inline', 'use <id> here'], 'use <id> here'),
    ('inline `code` and **bold**', ['inline', 'run `x()` **now**'], 'run <code>x()</> <strong>now</>'),
    ('markdown inline unchanged', ['inline_md', 'a *b* [c](d) <i>e</i>'], 'a <em>b</> <span.hub-md__a>c</> e'),
]
BLOCKS = [
    ('one-space top-level list is level 0', 'Features:\n - one\n - two\n - three', [['h', 0], ['li', 0], ['li', 0], ['li', 0]]),
    ('nested bullet under an item is level 1', 'Usage:\n- parent\n • child\n • child 2\n- next', [['h', 0], ['li', 0], ['li', 1], ['li', 1], ['li', 0]]),
    ('three levels', '- a\n  - b\n    - c\n  - d\n- e', [['li', 0], ['li', 1], ['li', 2], ['li', 1], ['li', 0]]),
    ('a paragraph ends the list', ' - a\n   - b\nText here.\n   - c', [['li', 0], ['li', 1], ['p', 0], ['li', 0]]),
    ('<script> line kept in plain text', 'Usage:\n<script src="a.js"></script>\nEnd.', [['h', 0], ['p', 0]]),
]

prog = STUB + fn('mdInline') + fn('mdBlocks') + r"""
var inp = JSON.parse(require('fs').readFileSync(process.argv[2], 'utf8')), out = {};
out.inline = inp.cases.map(function (c) { return show(mdInline(c[1], c[0] === 'inline')).replace(/^<#frag>|<\/>$/g, ''); });
out.blocks = inp.blocks.map(function (b) { return mdBlocks(b, true).map(function (x) { return [x.k, x.d || 0]; }); });
out.texts = inp.blocks.map(function (b) { return mdBlocks(b, true).map(function (x) { return x.t; }); });
var nested = 0, items = 0;
inp.about.forEach(function (a) {
    var prev = null;
    mdBlocks(a, true).forEach(function (x) { if (x.k === 'li') { items++; if (x.d > 0 && (!prev || prev.k !== 'li')) nested++; } prev = x; });
});
out.catalog = [items, nested];
console.log(JSON.stringify(out));
"""

about = []
if len(sys.argv) > 1:
    for p in json.load(open(sys.argv[1], encoding='utf-8'))['plugins']:
        for k in ('about', 'adescr', 'ldescr', 'descr'):
            if isinstance(p.get(k), str) and '\n' in p[k].strip():
                about.append(p[k])

with tempfile.TemporaryDirectory() as tmp:
    inp, js = os.path.join(tmp, 'in.json'), os.path.join(tmp, 't.js')
    json.dump({'cases': [c[1] for c in CASES], 'blocks': [b[1] for b in BLOCKS], 'about': about}, open(inp, 'w', encoding='utf-8'))
    open(js, 'w', encoding='utf-8').write(prog)
    r = subprocess.run(['node', js, inp], capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stderr)
    res = json.loads(r.stdout)

fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    fails += not ok
    print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, '' if ok else ': got %r, want %r' % (got, want)))


for (name, _, want), got in zip(CASES, res['inline']):
    check(name, got, want)
for (name, _, want), got in zip(BLOCKS, res['blocks']):
    check(name, got, want)
check('<script> line text kept', res['texts'][4][1], '<script src="a.js"></script>\nEnd.')
if about:
    items, nested = res['catalog']
    print('     catalog: %d multi-line texts, %d list items' % (len(about), items))
    check('catalog: no list item nested without a parent item', nested, 0)
print('%d failed' % fails)
sys.exit(1 if fails else 0)
