"""Description extractors of build.py on synthetic inputs (no network): script manifest / label / top comment, code hints,
README section + anchor, twins, foreign store files, lampaguide «Возможности», ai_descr key.

Usage: python3 build/tests/test_descr.py"""
import hashlib, importlib.util, os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location('build', os.path.join(ROOT, 'build', 'build.py'))
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    fails += not ok
    print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, '' if ok else ': got %r, want %r' % (got, want)))


# comments are stripped, but '//' inside strings (URLs) survives
code = B.strip_comments("var u = 'https://x.io/a.js'; // iptv note\n/* epg block */ var b = \"//y\";")
check('strip_comments keeps URLs in strings', ('https://x.io/a.js' in code, '//y' in code, 'iptv' in code, 'epg' in code),
      (True, True, False, False))

# manifest object with a Lang key, far beyond the old 120K slice
body = ('var pad = "%s";\n' % ('x' * 130_000) +
        "Lampa.Lang.add({my_plugin_descr: {ru: 'Показывает рейтинги Кинопоиска на карточках фильмов', en: 'Shows ratings'}});\n"
        "var manifest = {type: 'other', name: 'Ratings', description: Lampa.Lang.translate('my_plugin_descr'), version: '1.0'};\n")
check('manifest description via Lang key (full body)', B.script_info(body, 'Ratings', False)[0],
      ('Показывает рейтинги Кинопоиска на карточках фильмов', 'manifest'))

# «Описание:» label
body = "(function(){\n// Описание: добавляет кнопку перезагрузки в верхнюю панель Lampa\nvar a = 1;\n})();"
check('label «Описание:»', B.script_info(body, 'Reload', False)[0], ('добавляет кнопку перезагрузки в верхнюю панель Lampa', 'label'))

# top comment before code; a code-step note and a changelog are not descriptions
body = "/*\n * Quick Reload — adds a reload button to the Lampa header\n */\n(function(){ var a = 1; })();"
check('top comment', B.script_info(body, 'Quick Reload', False)[0], ('Quick Reload — adds a reload button to the Lampa header', 'header'))
check('top comment skipped when the store has an about', B.script_info(body, 'Quick Reload', True)[0], None)
check('code-step note is not a description', B.top_comment("(function(){\n// Защита от повторной загрузки плагина Lampa\nvar a;", 'x'), None)
check('changelog is not a description', B.top_comment("/* 20.10.2022 - Remove cdnmovies and fix search in Lampa */\nvar a;", 'x'), None)
check('HTML error page gives nothing', B.script_info('<!DOCTYPE html><html><head><title>404</title>', 'x', False), (None, None))

# hints: from code only; a comment that mentions iptv must not make it a TV plugin
body = ("// works with iptv playlists too\n(function(){\nLampa.Listener.follow('full', function(e){});\n"
        "Lampa.SettingsApi.addComponent({component: 'rt', name: 'Рейтинги'});\n"
        "Lampa.SettingsApi.addParam({component: 'rt', param: {name: 'rt_on', type: 'trigger'}, field: {name: 'Показывать IMDb'}});\n})();")
h = B.script_info(body, 'x', False)[1] or {}
check('hints.in from code, not from comments', ('Карточка фильма' in h.get('in', []), 'ТВ-каналы' in h.get('in', [])), (True, False))
check('hints.set names the settings section', (h.get('set') or '').startswith('Раздел «Рейтинги»'), True)

# README: own section of a multi-plugin README, anchor the client's mdSlug() finds
md = "# My plugins\nIntro.\n\n## Рейтинги (rating.js)\nПоказывает рейтинги IMDb и КиноПоиска на карточке.\n\n## Погода\nweather.js shows weather.\n"
sec = B.md_section(md, 'https://me.github.io/rating.js')
check('md_section anchor', sec and sec[0], 'рейтинги-ratingjs')
check('md_section text', sec and sec[1].strip(), 'Показывает рейтинги IMDb и КиноПоиска на карточке.')
check('md_slug like the client', B.md_slug('  Hello, World! v2 '), 'hello-world-v2')
rep = ('## Онлайн\n\nо\n\n### Установка\n\nhttps://u.github.io/r/on.js\n\n## Торренты\n\nт\n\n### Установка\n\nhttps://u.github.io/r/tr.js\n\n'
       '## Прочее\n\nx\n\ny\n\nz\n')
check('md_section: repeated subheading gives way to the unique parent',
      [(B.md_section(rep, 'https://u.github.io/r/%s.js' % n) or [None])[0] for n in ('on', 'tr')], ['онлайн', 'торренты'])
check('md_section: reviewer README (last section spans half of it)',
      [(B.md_section('## Онлайн\n### Установка\nhttps://u.github.io/r/on.js\n## Торренты\n### Установка\nhttps://u.github.io/r/tr.js\n',
                     'https://u.github.io/r/%s.js' % n) or [None])[0] for n in ('on', 'tr')], ['онлайн', 'торренты'])
check('md_section: no unique heading -> None',
      B.md_section('### Установка\n\nhttps://u.github.io/r/on.js\n\n### Установка\n\nhttps://u.github.io/r/tr.js\n', 'https://u.github.io/r/tr.js'), None)
check('md_section: commented-out heading is skipped like mdBlocks()',
      (B.md_section('<!--\n## Hidden\n-->\n## Visible\n\nhttps://u.github.io/r/tr.js\n\n## Other\n\na\n\nb\n\nc\n', 'https://u.github.io/r/tr.js') or [None])[0], 'visible')
check('shingles: stable hash (no per-process salt)', min(B.shingles('var a = 1; var b = 2; var c = 3;')[1]), 1161849542187002851)
m = {'repo': 'me/me.github.io', 'branch': 'main', 'readme_path': 'README.md', '_md': md, 'rimg': 'https://x/cover.png'}
rp = B.readme_parts({'url': 'https://me.github.io/rating.js'}, m, True)
check('multi-plugin README: repo picture is a cover, not img', (rp.get('img'), rp.get('cover'), rp.get('rd_anchor')),
      (None, 'https://x/cover.png', 'рейтинги-ratingjs'))
rp = B.readme_parts({'url': 'https://me.github.io/rating.js'}, dict(m, _md='# One\n\nЭтот плагин показывает погоду на главной странице Lampa.\n'), False)
check('single-plugin README: first paragraph + img', (rp.get('descr'), rp.get('img')),
      ('Этот плагин показывает погоду на главной странице Lampa.', 'https://x/cover.png'))

# twins: a renamed copy of a trusted-store plugin gets its description; a different script does not
src = '\n'.join("Lampa.SettingsApi.addParam({component: 'c%d', param: {name: 'p%d', type: 'trigger'}});" % (i, i) for i in range(60))
other = '\n'.join("var q%d = document.querySelector('.card-%d'); q%d.remove();" % (i, i, i) for i in range(60))
B.BODIES.update({'store.io/a.js': src, 'copy.io/a.js': src + '\n// mine', 'diff.io/b.js': other})
plugins = [{'id': 'store.io/a.js', 'descr': 'Настройки отображения карточек в Lampa', 'sources': [sorted(B.TRUSTED_SOURCES)[0]]},
           {'id': 'copy.io/a.js'}, {'id': 'diff.io/b.js'}]
tw = B.find_twins(plugins, {'store.io/a.js'})
check('twin found only for the copy', {k: v['id'] for k, v in tw.items()}, {'copy.io/a.js': 'store.io/a.js'})
check('twin needs a trusted-source donor', B.find_twins([dict(plugins[0], sources=['github']), plugins[1]], {'store.io/a.js'}), {})

# foreign store files
check('ext_from_text JSON', B.ext_from_text('[{"name": "x", "url": "https://a.github.io/x.js", "descr": "Описание плагина икс"}]'),
      [('https://a.github.io/x.js', 'Описание плагина икс')])
check('ext_from_text addParam(itemON)', B.ext_from_text(
    "Lampa.SettingsApi.addParam({param: {name: 'a'}, field: {name: 'A', description: 'Погода на главной странице'}, "
    "onChange: function(v){ itemON('https://b.github.io/w.js', 'W') }});"), [('https://b.github.io/w.js', 'Погода на главной странице')])
check('ext_key_alt jsDelivr -> github.io', B.ext_key_alt('cdn.jsdelivr.net/gh/bob/bob.github.io@main/p.js'), 'bob.github.io/p.js')

# lampaguide «Возможности»
page = ('<section id="features"><h4>⚡ Быстро</h4><p>Грузится <b>мгновенно</b></p><h4>Удобно</h4><p>Пульт &amp; мышь</p></section>'
        '<section><h4>Other</h4><p>skip</p></section>')
check('lg_features', B.lg_features(page), 'Быстро — Грузится мгновенно; Удобно — Пульт & мышь')
check('lg_features <= 600 chars', len(B.lg_features('<section id="features">' + '<h4>A</h4><p>%s</p>' % ('слово ' * 300) + '</section>')) <= 600, True)

# ai_descr.json key
check('ai_key = sha256(body)[:12]', B.ai_key('var a;'), hashlib.sha256(b'var a;').hexdigest()[:12])

# enrich() wiring, offline (network stubbed): ai hit -> adescr, twin -> dsrc + descr_from, multi-plugin README -> cover + rd_anchor, hints
def offline(*a, **k):
    raise OSError('offline in tests')


B.get = B.gh_api = offline
B.resolve_repo = lambda p: None
B.BODIES.clear()
trusted = sorted(B.TRUSTED_SOURCES)[0]
ai_body = "(function(){ Lampa.Listener.follow('full', function(){}); var zz = 1; })();"
B.BODIES.update({'store.io/a.js': src, 'copy.io/a.js': src + '\n// mine', 'ai.io/x.js': ai_body,
                 'me.github.io/rating.js': ai_body + ' ', 'me.github.io/weather.js': ai_body + '  '})
B.load_ai_descr = lambda: {B.ai_key(ai_body): {'d': 'Автоописание плагина', 'm': 'test'}}
B.enrich_repo = lambda r: dict(m, repo=r)
ps = [{'id': 'store.io/a.js', 'url': 'https://store.io/a.js', 'name': 'a', 'descr': 'Настройки отображения карточек в Lampa', 'sources': [trusted]},
      {'id': 'copy.io/a.js', 'url': 'https://copy.io/a.js', 'name': 'a', 'sources': ['github']},
      {'id': 'ai.io/x.js', 'url': 'https://ai.io/x.js', 'name': 'x', 'sources': ['github']},
      {'id': 'me.github.io/rating.js', 'url': 'https://me.github.io/rating.js', 'name': 'rating', 'sources': ['github'], 'repo': 'me/me.github.io'},
      {'id': 'me.github.io/weather.js', 'url': 'https://me.github.io/weather.js', 'name': 'weather', 'sources': ['github'], 'repo': 'me/me.github.io'}]
B.enrich(ps, 0, frozenset({'store.io/a.js'}), {'entries': {}})
P = {p['id']: p for p in ps}
check('enrich: twin', (P['copy.io/a.js'].get('dsrc'), P['copy.io/a.js'].get('descr_from')), ('twin', 'store.io/a.js'))
check('enrich: ai_descr hit -> adescr', (P['ai.io/x.js'].get('adescr'), P['ai.io/x.js'].get('descr')), ('Автоописание плагина', None))
r = P['me.github.io/rating.js']
check('enrich: multi-plugin README', (r.get('rd_anchor'), r.get('cover'), r.get('img'), r.get('dsrc')),
      ('рейтинги-ratingjs', 'https://x/cover.png', None, 'readme'))
check('enrich: hints', P['ai.io/x.js'].get('hints', {}).get('in'), ['Карточка фильма'])

# url moved to the GitHub copy found by search_source(): equal after norm_body() only, so sig.h must follow the new body
tab_body = "(function(){\n\tLampa.Listener.follow('full', function(){});\n})();"
gh_body = "(function(){\n  Lampa.Listener.follow('full', function(){});\n})();"
B.BODIES.clear()
B.BODIES['host.example/foo.js'] = tab_body
B.time.sleep = lambda s: None
B.gh_cached = lambda path: ({'items': [{'repository': {'full_name': 'o/r'}, 'path': 'foo.js'}]} if path.startswith('/search/')
                            else {'fork': False, 'stargazers_count': 1, 'default_branch': 'main'})
B.get = lambda url, *a, **k: (200, {}, gh_body.encode('utf-8'))
B.enrich_repo = lambda r: {'repo': r, 'branch': 'main', '_md': ''}
mv = {'id': 'host.example/foo.js', 'url': 'https://host.example/foo.js', 'name': 'foo', 'sources': ['github'], 'sig': {'h': B.sig_hash(tab_body)}}
B.enrich([mv], 1, frozenset(), {'entries': {}})
check('enrich: moved url gets the sig of the GitHub body', (mv['url'], mv.get('sig')),
      ('https://cdn.jsdelivr.net/gh/o/r@main/foo.js', {'h': B.sig_hash(gh_body)}))
check('enrich: sig of the old body differs (whitespace only)', B.sig_hash(tab_body) != B.sig_hash(gh_body), True)

print('%d failed' % fails)
raise SystemExit(1 if fails else 0)
