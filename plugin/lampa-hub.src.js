/*
 * Lampa Hub — единый магазин плагинов.
 * Объединяет магазины lampaplugins / k03mad / skaztv / bylampa / lampaguide + автопоиск на GitHub,
 * убирает дубли, ведёт историю (название, версия, дата, описание, источники и т.д.).
 * Каталог собирается build/build.py в seed.json рядом со скриптом и качается при первом открытии хаба
 * (Lampa грузит плагин с ?reset=..., поэтому вшитый каталог скачивался бы при каждом запуске); на устройстве обновляется сам.
 */
(function () {
    'use strict';

    /* the build catalog is not baked in: it is fetched from SEED_URL (versioned, so the browser caches it) on first use */
    var SEED = null, SEED_URL = /*__SEED_URL__*/'';
    /* fields only the plugin window needs live in a separate file (baked next to the seed), loaded on the first open of a plugin window */
    var DETAILS = null, DETAILS_URL = /*__DETAILS_URL__*/'';
    var HUB_VERSION = '1.0.0';
    var K_SET = 'lampa_hub_settings', K_CACHE = 'lampa_hub_cache', K_HIST = 'lampa_hub_history';
    var GH_GROUP = 'Найдено в GitHub';
    /* the hub itself: where it is published and the repo GitHub discovery must skip */
    var HUB_REPO = 'sanprojects/lampa-hub', HUB_URL = 'https://sanprojects.github.io/lampa-hub/lampa-hub.js';
    var SELF_URL = (function () { try { return document.currentScript && document.currentScript.src || ''; } catch (e) { return ''; } })();
    var seedState = SEED_URL ? 0 : 2, seedWait = [];   /* 0 not loaded, 1 loading, 2 done (loaded or failed) */
    function relHref(rel, base) {
        try { return new URL(rel, base.split('?')[0]).href; } catch (e) { return base.split('?')[0].replace(/[^/]*$/, '') + rel; }
    }
    function seedHref(base) { return relHref(SEED_URL, base); }
    var seedSlow = 0, seedLoud = false;
    function withSeed(cb, quiet) {
        if (seedState === 2) return cb();
        seedWait.push(cb);
        /* a user action joining a quiet background load still gets the progress note */
        if (!quiet && !seedLoud) { seedLoud = true; seedSlow = setTimeout(function () { noty('Загружаю каталог…'); }, 700); }
        if (seedState === 1) return;
        seedState = 1;
        function fin(ok) {
            clearTimeout(seedSlow); seedState = 2; instMemo = null; catMemo = null;
            if (!ok && seedLoud) noty('Каталог сборки недоступен — показываю сохранённый на устройстве');
            seedLoud = false;
            var w = seedWait; seedWait = [];
            w.forEach(function (f) { try { f(); } catch (e) { console.error('lampa_hub', e); } });
            if (!SEED) seedState = 0;   /* failed: the callbacks ran on the device cache, the next use tries again */
        }
        /* the script's own address first (a mirror or a self-hosted copy), the published hub as the fallback */
        var urls = [seedHref(SELF_URL || HUB_URL), seedHref(HUB_URL)].filter(function (u, i, a) { return a.indexOf(u) === i; });
        (function next(i) {
            httpJSON(urls[i], { timeout: 60000 }, function (j) {
                if (j && j.plugins) {
                    /* the build omits id when it equals keyOf(url) */
                    j.plugins.forEach(function (p) { p.id = p.id || keyOf(p.url); });
                    SEED = j; return fin(true);
                }
                if (i + 1 < urls.length) return next(i + 1);
                fin(false);
            }, function () { if (i + 1 < urls.length) return next(i + 1); fin(false); });
        })(0);
    }
    /* Detail-only fields (the build moves them out of the seed, keep in sync with DETAIL_FIELDS in build/build.py):
       issues, owner_type, owner_followers, owner_repos, created, license, ldescr, rd, homepage.
       They are read only by showDetail / githubBlock / readmeNodes; buildCatalog just carries them over.
       applyDetails() copies whatever fields details.json holds, so the two lists may drift without breaking the client. */
    var detState = DETAILS_URL ? 0 : 2, detWait = [];   /* 0 not loaded, 1 loading, 2 done (loaded or failed) */
    function withDetails(cb) {
        if (detState === 2) return cb();
        detWait.push(cb);
        if (detState === 1) return;
        detState = 1;
        function fin() {
            detState = 2;
            var w = detWait; detWait = [];
            w.forEach(function (f) { try { f(); } catch (e) { console.error('lampa_hub', e); } });
            if (!DETAILS) detState = 0;   /* failed: the window stays without those rows, the next open tries again */
        }
        /* same order as the seed: the script's own address, then the published hub */
        var urls = [relHref(DETAILS_URL, SELF_URL || HUB_URL), relHref(DETAILS_URL, HUB_URL)].filter(function (u, i, a) { return a.indexOf(u) === i; });
        (function next(i) {
            httpJSON(urls[i], { timeout: 30000 }, function (j) {
                if (j && typeof j === 'object' && !Array.isArray(j)) { DETAILS = j; return fin(); }
                if (i + 1 < urls.length) return next(i + 1);
                fin();
            }, function () { if (i + 1 < urls.length) return next(i + 1); fin(); });
        })(0);
    }
    /* copy the detail fields of p from details.json; fresher values already on p (device cache) win */
    function applyDetails(p) {
        var d = DETAILS && DETAILS[p.id];
        if (!d) return false;
        each(d, function (v, f) { if (p[f] == null && v != null) p[f] = v; });
        return true;
    }
    var STORES = [
        { name: 'lampaplugins', url: 'https://lampaplugins.github.io/store/extensions.json', kind: 'json' },
        { name: 'k03mad', url: 'https://k03mad.github.io/lampa/store.json', kind: 'json' },
        { name: 'skaztv', url: 'https://skaztv.online/extensions.json', kind: 'json' },
        { name: 'bylampa', url: 'https://bylampa.github.io/addon.js', kind: 'bylampa' },
        { name: 'lampaguide', url: 'https://lampaguide.com/plugins', kind: 'lampaguide' }
    ];
    var PRIORITY = ['lampaplugins', 'skaztv', 'k03mad', 'bylampa', 'lampaguide', 'github'];
    /* доверенные источники: магазины, из которых собран хаб (их плагины идут первыми) */
    var TRUSTED = ['lampaplugins', 'skaztv', 'k03mad', 'bylampa', 'lampaguide'];
    var GH_QUERIES = ['topic:lampa-plugin', 'topic:lampa-plugins', 'topic:lampa-tv', 'lampa plugin in:name,description fork:false'];

    /* ------------------------------------------------------------------ helpers */
    function ls(k, d) { try { var v = Lampa.Storage.get(k, d === undefined ? '{}' : d); return v == null ? d : v; } catch (e) { return d; } }
    function lset(k, v) { try { Lampa.Storage.set(k, v); } catch (e) { /* quota */ } }
    function today() { return new Date().toISOString().slice(0, 10); }
    function noty(t) { try { Lampa.Noty.show(t); } catch (e) { /* ignore */ } }
    function each(o, f) { for (var k in o) if (Object.prototype.hasOwnProperty.call(o, k)) f(o[k], k); }
    function clip(s, n) { s = (s || '') + ''; s = s.replace(/\s+/g, ' ').trim(); return s.length > n ? s.slice(0, n - 1) + '…' : s; }
    function esc(s) { return $('<div>').text(s == null ? '' : s).html(); }

    function settings() {
        var s = ls(K_SET, {});
        if (typeof s !== 'object' || !s) s = {};
        if (s.github === undefined) s.github = true;
        if (s.interval === undefined) s.interval = 24;
        if (s.auto === undefined) s.auto = true;
        if (!s.stores) s.stores = [];
        if (s.token === undefined) s.token = '';
        if (s.query === undefined) s.query = '';
        if (s.hide_github === undefined) s.hide_github = false;
        if (s.hide_risk === undefined) s.hide_risk = false;
        return s;
    }
    function saveSettings(s) { lset(K_SET, s); catMemo = null; }

    function cache() {
        var c = ls(K_CACHE, {});
        if (typeof c !== 'object' || !c) c = {};
        c.raw = c.raw || [];
        c.sources = c.sources || {};
        c.gh = c.gh || { repos: {}, rejected: {} };
        c.probe = c.probe || {};
        return c;
    }
    function saveCache(c) { lset(K_CACHE, c); catMemo = null; }

    /* same normalisation as build.py key() + Lampa's own plugin url rewrites */
    function keyOf(url) {
        var u = (url + '').trim().replace('cub.watch', 'cub.red').replace('bwa.to', 'bwa.ad');
        var m = u.match(/^(?:[a-z]+:)?\/\/([^\/?#]+)([^?#]*)(?:\?([^#]*))?/i);
        if (!m) return u.toLowerCase();
        var host = m[1].toLowerCase().replace(/^www\./, '');
        var q = (m[3] || '').split('&').filter(function (p) { return p && !/^(v|ver|version|t|_|cache|rnd|reset|logged|origin|email)=/i.test(p); }).join('&');
        return host + m[2].replace(/\/+$/, '') + (q ? '?' + q : '');
    }

    /* ------------------------------------------------------------------ http */
    function http(url, opt, ok, fail) {
        opt = opt || {};
        var done = false;
        function fin(f, a, b) { if (!done) { done = true; f(a, b); } }
        function native() {
            try {
                var net = new Lampa.Reguest();
                net.timeout(opt.timeout || 15000);
                net.native(url, function (d) { fin(ok, typeof d === 'string' ? d : JSON.stringify(d), {}); },
                    function (e) { fin(fail, e); }, false, { dataType: 'text' });
            } catch (e) { fin(fail, e); }
        }
        try {
            var x = new XMLHttpRequest();
            x.open('GET', url, true);
            x.timeout = opt.timeout || 15000;
            if (opt.headers) each(opt.headers, function (v, k) { x.setRequestHeader(k, v); });
            x.onload = function () {
                if (x.status >= 200 && x.status < 300) {
                    fin(ok, x.responseText, { 'last-modified': x.getResponseHeader('Last-Modified'), status: x.status,
                        remaining: x.getResponseHeader('X-RateLimit-Remaining') });
                } else if (x.status === 403 || x.status === 429) { fin(fail, { status: x.status, rate: true }); }
                else { fin(fail, { status: x.status }); }
            };
            x.onerror = x.ontimeout = function () { if (opt.nofallback) fin(fail, { status: 0 }); else { done = false; native(); } };
            x.send();
        } catch (e) { native(); }
    }
    function httpJSON(url, opt, ok, fail) {
        http(url, opt, function (t, h) { var j; try { j = JSON.parse(t); } catch (e) { return fail({ parse: true }); } ok(j, h); }, fail);
    }

    /* live "does the plugin work" check, same idea as Lampa's own extensions page:
       download the script, a body mentioning "Lampa." = works (200), otherwise 500; a failed request = its status / 404 */
    /* Only installed plugins and the open plugin window are checked live; other cards trust the build's probe (probeStat). */
    var K_STAT = 'lampa_hub_status', STAT_TTL = 3 * 36e5, statMem = null, statJobs = [], statBusy = 0, statInflight = {}, statTimer = 0;
    function statPrune(m) { var lim = Date.now() - STAT_TTL; each(m, function (r, u) { if (!r || !(r.t > lim)) delete m[u]; }); return m; }
    function statAll() { if (!statMem) { statMem = ls(K_STAT, {}); if (typeof statMem !== 'object' || !statMem) statMem = {}; statPrune(statMem); } return statMem; }
    function statFresh(url) { var r = statAll()[url]; return r && Date.now() - r.t < STAT_TTL ? r : null; }
    /* one storage write per burst of answers, expired entries dropped */
    function statSave() {
        clearTimeout(statTimer);
        statTimer = setTimeout(function () { lset(K_STAT, statPrune(statAll())); }, 2000);
    }
    /* status from the build probe, no network: same codes as the live check */
    function probeStat(pr) {
        if (!pr || pr.http == null) return { code: '?', ok: 2, txt: 'Не проверялся' };
        if (pr.http === 200) return pr.lampa === false ? { code: 500, ok: 0, txt: 'Плагин не подтверждён · по сборке' } : { code: 200, ok: 1, txt: 'Рабочий · по сборке' };
        return { code: pr.http || 404, ok: 0, txt: 'Ошибка · по сборке' };
    }
    function statPump() {
        while (statBusy < 4 && statJobs.length) {
            statBusy++;
            (function (j) {
                function fin(r) {
                    r.t = Date.now(); statAll()[j.url] = r;
                    statSave();
                    statBusy--;
                    var cbs = statInflight[j.url] || []; delete statInflight[j.url];
                    cbs.forEach(function (cb) { try { cb(r); } catch (e) { console.error('lampa_hub', e); } });
                    statPump();
                }
                http(j.url, { timeout: 5000 }, function (body) {
                    /* the body is here anyway: an installed plugin gets its code hash compared (j.url is p.url) */
                    if (j.p && j.p.url === j.url && installedMap()[j.p.id]) { try { seeBody(j.p, body); } catch (e) { /* ignore */ } }
                    fin(/Lampa\./.test(body) ? { code: 200, ok: 1, txt: 'Рабочий' } : { code: 500, ok: 0, txt: 'Плагин не подтверждён' });
                }, function (e) {
                    var st = e && e.status;
                    if (!st && j.probe && j.probe.http === 200 && j.probe.lampa) fin({ code: 200, ok: 2, txt: 'Рабочий · по сборке' });
                    else fin({ code: st || 404, ok: 0, txt: 'Ошибка' });
                });
            })(statJobs.shift());
        }
    }
    /* p (optional): the plugin, so an installed one gets its code hash compared on the way */
    function statCheck(url, probe, cb, p) {
        var r = statFresh(url);
        if (r) return cb(r, true);
        /* the same URL asked from several rows / the window: one request, every caller gets the answer */
        if (statInflight[url]) return statInflight[url].push(cb);
        statInflight[url] = [cb];
        statJobs.push({ url: url, probe: probe, p: p }); statPump();
    }
    function loadFailed(url) { try { return (Lampa.Plugins.errors() || []).indexOf(url) >= 0; } catch (e) { return false; } }

    /* ------------------------------------------------------------------ source parsers */
    var GROUPS = { 'онлайн видео': 'Онлайн', 'онлайн': 'Онлайн', 'телевидение': 'ТВ', 'управление': 'Управление', 'разное': 'Разное',
        'мои': 'Разное', 'сообщество': 'Разное', 'интерфейс': 'Интерфейс', 'торренты': 'Торренты', 'тв': 'ТВ', 'радио': 'Радио',
        'музыка': 'Музыка', '18+': '18+', 'tmdb proxy': 'TMDB Proxy' };
    function normGroup(g) {
        if (!g) return null;
        g = (g + '').trim();
        if (g.charAt(0) === '@' || g.toLowerCase() === 'популярные') return null;
        return GROUPS[g.toLowerCase()] || g;
    }
    /* '{' / '}' rejected: Lampa expands {storage_*} templates in plugin URLs, which would leak settings into the request */
    function validUrl(u) { return /^https?:\/\/[^\s<>{}]+$/.test((u + '').trim()); }

    function parseJsonStore(name, data) {
        var out = [];
        (data.results || []).forEach(function (g) {
            (g.results || []).forEach(function (r) {
                out.push({ url: r.link, name: r.name, source: name, descr: r.descr, author: r.author, version: r.version,
                    group: normGroup(g.title), popular: g.hpu === 'best' || undefined });
            });
        });
        return out;
    }
    function parseBylampa(name, text) {
        var CAT = { interface: 'Интерфейс', management: 'Управление', music: 'Музыка', online: 'Онлайн', radio: 'Радио', sisi: '18+',
            tmdb_proxy: 'TMDB Proxy', tv: 'ТВ', torrent: 'Торренты' };
        var out = [];
        text.split('Lampa.SettingsApi.addParam(').forEach(function (b) {
            var m = b.match(/itemON\(\s*['"]([^'"]+)['"]\s*,\s*['"]([^'"]*)['"]\s*,\s*['"]([^'"]*)['"]/);
            if (!m) return;
            var c = b.match(/component:\s*['"]add_(\w+?)_plugin['"]/);
            var d = b.match(/field:\s*\{[^}]*?description:\s*'((?:[^'\\]|\\.)*)'/);
            out.push({ url: m[1], name: m[2], source: name, author: m[3], descr: d ? d[1].replace(/\\'/g, "'") : null, group: c ? CAT[c[1]] : null });
        });
        return out;
    }
    function parseLampaguide(name, text) {
        var SEC = { online: 'Онлайн', torrent: 'Торренты', tv: 'ТВ', interface: 'Интерфейс', tools: 'Инструменты', integration: 'Интеграции',
            mediaserver: 'Медиасерверы', stores: 'Магазины', radio: 'Радио', adult: '18+', special: 'Специальные', system: 'Системные' };
        var out = [];
        var doc = new DOMParser().parseFromString(text, 'text/html');
        var secs = doc.querySelectorAll('section[id$="-plugins"]');
        for (var i = 0; i < secs.length; i++) {
            var sec = secs[i].id.replace(/-plugins$/, '');
            var cards = secs[i].querySelectorAll('.plugin-card');
            for (var j = 0; j < cards.length; j++) {
                var c = cards[j], code = c.querySelector('code'), a = c.querySelector('h3 a'), p = c.querySelector('p'), st = c.querySelector('.plugin-status');
                var url = code ? code.textContent.trim() : '';
                if (!validUrl(url) || !a) continue;
                out.push({ url: url, name: a.textContent.replace(/^[^\w\[(А-Яа-я]+/, '').trim(), source: name, group: SEC[sec],
                    descr: p ? p.textContent.replace(/\s*Плагин для Lampa: адрес для установки, статус и пошаговая инструкция\.?/, '').trim() : null,
                    status: st ? st.className.split(/\s+/).pop() : null, page: a.getAttribute('href') ? 'https://lampaguide.com' + a.getAttribute('href') : null });
            }
        }
        return out;
    }

    /* script header probing: version / description / Last-Modified */
    var RE_VER = [/@version\s+v?([\w.\-+]+)/i, /\bversion['"]?\s*[:=]\s*['"]v?(\d[\w.\-+]*)['"]/i, /\bplugin_version\s*=\s*['"]v?(\d[\w.\-+]*)['"]/i,
        /\bVERSION\s*=\s*['"]v?(\d[\w.\-+]*)['"]/, /\/\/\s*v(?:ersion)?[:\s]\s*v?(\d+\.\d+[\w.\-+]*)/i];
    function parseScript(txt, headers) {
        var info = { checked: today(), http: 200 };
        txt = txt.slice(0, 120000);
        for (var i = 0; i < RE_VER.length; i++) { var m = txt.match(RE_VER[i]); if (m) { info.ver_parsed = m[1]; break; } }
        var d = txt.match(/@description\s+(.+)/) || txt.match(/\bdescription['"]?\s*:\s*['"]([^'"\n]{8,200})['"]/);
        if (d) info.descr_parsed = d[1].trim();
        var a = txt.match(/@(?:author|autor)\s+(.+)/);
        if (a) info.author_parsed = a[1].trim();
        info.lampa = /\bLampa\b/.test(txt);
        info.size = txt.length;
        if (headers && headers['last-modified']) { var t = new Date(headers['last-modified']); if (!isNaN(t)) info.updated = t.toISOString().slice(0, 10); }
        return info;
    }

    /* ------------------------------------------------------------------ catalog merge */
    function rank(s) { var i = PRIORITY.indexOf(s); return i < 0 ? 99 : i; }

    /* the merged catalog is cached: it is rebuilt only after the seed, the device cache or the settings change */
    var catMemo = null;
    function buildCatalog() {
        /* a copy of the list (callers push into it); the plugin objects are shared */
        if (!catMemo) catMemo = mergeCatalog();
        return catMemo.slice();
    }
    function mergeCatalog() {
        var byk = {}, order = [];
        function take(p) {
            var k = p.id || keyOf(p.url);
            var e = byk[k];
            if (!e) { e = byk[k] = JSON.parse(JSON.stringify(p)); e.id = k; e.sources = e.sources || []; order.push(k); return; }
            if (e.url !== p.url && p.url && (e.mirrors || []).indexOf(p.url) < 0) e.mirrors = (e.mirrors || []).concat([p.url]);
            ['author', 'version', 'page', 'img', 'status', 'updated', 'repo', 'stars', 'pushed', 'created', 'topics', 'license', 'homepage', 'popular', 'probe',
                'about', 'adescr', 'hints', 'cover', 'sig'].forEach(function (f) {
                if (e[f] == null && p[f] != null) e[f] = p[f];
            });
            if (p.descr && (!e.descr || p.descr.length > e.descr.length)) e.descr = p.descr;
            (p.sources || []).forEach(function (s) { if (e.sources.indexOf(s) < 0) e.sources.push(s); });
            if (p.group && (e.group === 'Разное' || !e.group) && p.group !== GH_GROUP) e.group = p.group;
        }
        (SEED && SEED.plugins || []).forEach(function (p) { p.id = p.id || keyOf(p.url); take(p); });
        var c = cache();
        c.raw.forEach(function (r) {
            if (!r.url || !validUrl(r.url)) return;
            var k = keyOf(r.url);
            take({ id: k, name: r.name || k, url: r.url, author: r.author, descr: r.descr, version: r.version, group: r.group || 'Разное',
                sources: [r.source], page: r.page, status: r.status, popular: r.popular, repo: r.repo, stars: r.stars, pushed: r.pushed,
                created: r.created, topics: r.topics, license: r.license, homepage: r.homepage, found: r.found });
        });
        var list = order.map(function (k) {
            var e = byk[k], pr = c.probe[k];
            if (pr && pr.http === 200) {
                if (pr.ver_parsed && !e.version) e.version = pr.ver_parsed;
                if (pr.updated) e.updated = pr.updated;
                if (pr.descr_parsed && !e.descr) e.descr = pr.descr_parsed;
                e.probe = pr;
            }
            if (!e.updated && e.pushed) e.updated = e.pushed;
            e.sources.sort(function (a, b) { return rank(a) - rank(b); });
            return e;
        });
        return list;
    }

    /* ------------------------------------------------------------------ history */
    function history() { var h = ls(K_HIST, '[]'); return Object.prototype.toString.call(h) === '[object Array]' ? h : []; }
    /* evs: [[type, p, extra], ...] — one read and one storage write for the whole batch */
    function logEvents(evs) {
        if (!evs.length) return;
        var h = history(), ts = Date.now(), d = today();
        evs.forEach(function (ev) {
            var type = ev[0], p = ev[1], extra = ev[2];
            h.unshift({ ts: ts, date: d, type: type, id: p.id, name: p.name, version: p.version || null, updated: p.updated || null,
                descr: p.descr || null, url: p.url, author: p.author || null, group: p.group || null, sources: p.sources || [], extra: extra || null });
        });
        lset(K_HIST, h.slice(0, 600));
    }
    function logEvent(type, p, extra) { logEvents([[type, p, extra]]); }
    var TYPE_TXT = { installed: 'установлен', removed: 'удалён', updated: 'обновление версии', 'new': 'новый в каталоге', enabled: 'включён', disabled: 'выключен', checked: 'проверен',
        changed: 'код изменился' };
    /* id -> ts of the latest 'installed' event (plugins added outside the hub have none) */
    function instDates() {
        var m = {};
        history().forEach(function (h) { if (h.type === 'installed' && !(m[h.id] > h.ts)) m[h.id] = h.ts; });
        return m;
    }

    /* ------------------------------------------------------------------ code hash of installed plugins (catalog sig.h) */
    /* FNV-1a 32-bit over the UTF-8 bytes, '\r' removed and trimmed: the same as sig_hash() in build/build.py.
       ES5: no Math.imul, the multiplication by 0x01000193 is spelled as shifts and adds, kept 32-bit by >>> 0 */
    function fnv1a(s) {
        s = unescape(encodeURIComponent((s + '').replace(/\r/g, '').trim()));
        var h = 0x811c9dc5;
        for (var i = 0; i < s.length; i++) {
            h ^= s.charCodeAt(i);
            h = (h + (h << 1) + (h << 4) + (h << 7) + (h << 8) + (h << 24)) >>> 0;
        }
        return ('0000000' + h.toString(16)).slice(-8);
    }
    /* id -> { h: last hash seen on the device, t: when, ch: when a change was seen } */
    var K_SIG = 'lampa_hub_sigs', sigMem = null;
    function sigAll() { if (!sigMem) { sigMem = ls(K_SIG, {}); if (typeof sigMem !== 'object' || !sigMem) sigMem = {}; } return sigMem; }
    function sigSave() { lset(K_SIG, sigAll()); }
    /* body of an installed plugin fetched from p.url (the address the build hashed, never a mirror):
       a hash other than the last one seen here (or, the first time, other than the build's sig.h) is a 'changed' event.
       evs: collect the event instead of writing it (the caller logs and saves once) */
    function seeBody(p, body, evs) {
        var h = fnv1a(body), m = sigAll(), r = m[p.id], was = r ? r.h : p.sig && p.sig.h, now = Date.now();
        var ch = was && was !== h;
        if (ch) {
            var ev = ['changed', p, { from: was, to: h }];
            if (evs) evs.push(ev); else logEvent(ev[0], ev[1], ev[2]);
        }
        m[p.id] = { h: h, t: now, ch: ch ? now : (r && r.ch) || 0 };
        if (!evs) sigSave();
        return h;
    }

    /* ------------------------------------------------------------------ installed plugins */
    /* Установленные плагины: локальные (Lampa.Plugins) и из аккаунта CUB (account_plugins). Как и в оригинальном
       «Расширения», плагин из CUB можно включить/выключить (через Account.Api.pluginToggle); удаляется он неофициальным
       вызовом тем же API, что и сайт cub.red/plugins (POST <cub_domain>/api/plugins/remove {id}, заголовки token/profile). */
    var instMemo = null, cubMem = null;
    function dirty() { instMemo = null; cubMem = null; loadedMemo = null; }
    /* plugins that something else pulled in (another plugin's loader, a bundle): they run in this Lampa but are in neither
       Storage 'plugins' nor the CUB account, so «Расширения» does not list them either. Seen by their script tag / network entry */
    var loadedMemo = null;
    function loadedMap() {
        if (loadedMemo) return loadedMemo;
        var m = {}, urls = [];
        try { [].forEach.call(document.querySelectorAll('script[src]'), function (e) { urls.push(e.getAttribute('src')); }); } catch (e) { /* ignore */ }
        try { (performance.getEntriesByType('resource') || []).forEach(function (r) { if (r.initiatorType === 'script') urls.push(r.name); }); } catch (e) { /* ignore */ }
        urls.forEach(function (u) { if (u) { var k = keyOf(u); if (!m[k] || /[?&]email=/.test(u)) m[k] = u; } });
        return (loadedMemo = m);
    }
    function isLoaded(p) {
        var m = loadedMap();
        if (m[p.id]) return true;
        return (p.mirrors || []).some(function (u) { return m[keyOf(u)]; });
    }
    function cubAll() {
        if (!cubMem) {
            var a = ls('account_plugins', '[]');
            if (typeof a === 'string') { try { a = JSON.parse(a); } catch (e) { a = []; } }
            cubMem = Object.prototype.toString.call(a) === '[object Array]' ? a : [];
        }
        return cubMem;
    }
    /* Lampa refuses to load these (src/core/plugins.js: fixed list + cub blacklist cached in Storage 'plugins_blacklist') */
    var LAMPA_BLOCK = ['lipp.xyz', 'llpp.xyz', 'scabrum.github.io', 'bylampa.github.io', 'tinyurl.com', 't.me/', '4pda.', 'teletype.in', 'yotube.com'];
    var blockMemo = null;
    function isBlocked(url) {
        if (!blockMemo) { var c = ls('plugins_blacklist', '[]'); blockMemo = LAMPA_BLOCK.concat(Array.isArray(c) ? c : []).filter(function (b) { return typeof b === 'string' && b; }).map(function (b) { return b.toLowerCase(); }); }
        var u = String(url || '').toLowerCase();
        return blockMemo.some(function (b) { return u.indexOf(b) >= 0; });
    }
    function isHub(url) { var k = keyOf(url || ''); return k === keyOf(HUB_URL) || (k.indexOf('lampa-hub') >= 0 && /sanprojects/i.test(k)); }
    function installedMap() {
        if (instMemo) return instMemo;
        var m = {};
        /* ord: Lampa.Plugins.add appends, so the list index is the install order (bigger = newer); CUB-only ones get their account list index below every local one */
        try { Lampa.Plugins.get().forEach(function (p, i) { m[keyOf(p.url)] = { url: p.url, status: p.status ? 1 : 0, name: p.name, local: p, cub: null, ord: 100000 + i }; }); } catch (e) { /* ignore */ }
        cubAll().forEach(function (c, i) {
            if (!c || !c.url) return;
            var k = keyOf(c.url), v = m[k] || (m[k] = { url: c.url, status: 0, name: c.name, local: null, cub: null, ord: i });
            v.cub = c; v.status = v.status || c.status ? 1 : 0;
        });
        (SEED && SEED.plugins || []).forEach(function (p) {
            if (m[p.id]) return;
            /* the build may rewrite p.url (e.g. to jsDelivr) while keeping the old id: look up both */
            var a = m[keyOf(p.url)];
            if (a) { m[p.id] = a; return; }
            for (var i = 0; i < (p.mirrors || []).length; i++) { a = m[keyOf(p.mirrors[i])]; if (a) { m[p.id] = a; return; } }
        });
        /* the hub is running, so it is installed whatever URL it was added by (Pages, jsDelivr, http/https, CUB) */
        var self = SELF_URL && m[keyOf(SELF_URL)];
        if (!self) for (var k in m) if (isHub(m[k].url)) { self = m[k]; break; }
        if (!self) self = { url: SELF_URL || HUB_URL, status: 1, name: 'Хаб расширений', local: null, cub: null };
        m[keyOf(HUB_URL)] = self;
        (SEED && SEED.plugins || []).forEach(function (p) { if (p.repo === HUB_REPO || isHub(p.url)) m[p.id] = self; });
        return (instMemo = m);
    }
    /* что изменилось с момента запуска Lampa: плагины подключаются при старте, так что убранный плагин
       исчезает, а добавленный (не всегда) заработает полностью только после перезагрузки */
    var base = {};
    function touch(id) { if (!(id in base)) { var v = installedMap()[id]; base[id] = !!(v && v.status); } }
    function pending() {
        var inst = installedMap(), add = 0, rem = 0;
        Object.keys(base).forEach(function (id) {
            var now = !!(inst[id] && inst[id].status);
            if (now && !base[id]) add++;
            else if (!now && base[id]) rem++;
        });
        return { add: add, rem: rem };
    }
    function reloadSub() {
        var c = pending(), t = [];
        if (c.add) t.push('+' + c.add + ' установлено');
        if (c.rem) t.push('\u2212' + c.rem + ' убрано');
        return t.length ? t.join(', ') + ' — применить' : 'изменений нет';
    }
    var reloadNode = null;
    function syncReload() {
        if (!reloadNode) return;
        var c = pending();
        reloadNode.childNodes[1].textContent = reloadSub();
        reloadNode.className = reloadNode.className.replace(' hub-act--pending', '') + (c.add || c.rem ? ' hub-act--pending' : '');
    }

    /* start a just-added plugin now instead of at the next launch (the same call «Включить» makes); a plugin that is not written
       for a late start may still need the reload, which stays in the pending list */
    function liveLoad(pl) {
        try { loadedMemo = null; if (!isLoaded({ id: keyOf(pl.url), url: pl.url })) { Lampa.Plugins.push(pl); holdFocus(); } loadedMemo = null; } catch (e) { /* loads on next start */ }
    }
    /* a plugin that starts late may switch Lampa's controller to its own screen and take the focus out of the hub:
       a moment after it started, give the focus back to the list the user was on (only if the hub is still open and
       nothing of ours - the list, the menu, a window or a selector - holds the focus) */
    function holdFocus() {
        var pg = page;
        if (!pg) return;
        [600, 1800, 4500].forEach(function (ms) {
            setTimeout(function () {
                if (page !== pg) return;
                try {
                    var n = (Lampa.Controller.enabled() || {}).name || '';
                    if (!/^(lampa_hub|select|modal|input)/.test(n)) pg.toggle();
                } catch (e) { /* ignore */ }
            }, ms);
        });
    }
    function install(p, done) {
        if (installedMap()[p.id]) { noty('Уже установлен'); return done && done(); }
        if (isBlocked(p.url)) { noty('Lampa блокирует этот адрес — плагин не загрузится'); return done && done(); }
        touch(p.id);
        var np = { url: p.url, status: 1, name: p.name, author: p.author || '@hub' };
        Lampa.Plugins.add(np);
        liveLoad(np);
        dirty();
        logEvent('installed', p);
        noty('Установлен: ' + p.name);
        done && done();
    }
    /* «Установить в CUB»: тот же вызов, что и кнопка добавления на cub.red/plugins (POST plugins/create {url} → {plugin}) */
    function cubLogged() { try { return !!(Lampa.Account && Lampa.Account.Permit && Lampa.Account.Permit.access && Lampa.Account.Api && Lampa.Account.Api.load); } catch (e) { return false; } }
    function installCub(p, done) {
        var have = installedMap()[p.id];   /* installed only on this device is fine: this adds it to the account too */
        if (have && have.cub) { noty('Уже в CUB'); return done && done(); }
        if (isBlocked(p.url)) { noty('Lampa блокирует этот адрес — плагин не загрузится'); return done && done(); }
        touch(p.id);
        var fail = function () { noty('Не удалось добавить в CUB: нет связи или нет доступа'); done && done(); };
        try {
            Lampa.Account.Api.load('plugins/create', {}, { url: p.url }).then(function (r) {
                var np = r && r.plugin;
                if (!np) return fail();
                var list = cubAll().filter(function (c) { return c.id !== np.id; });
                list.push(np);
                lset('account_plugins', list);
                if (!have) liveLoad(np);
                dirty();
                logEvent('installed', p);
                noty('Установлен в CUB: ' + p.name);
                done && done();
            }, fail);
        } catch (e) { fail(); }
    }
    function uninstall(p, done) {
        var v = installedMap()[p.id];
        if (!v) return done && done();
        touch(p.id);
        /* одна и та же ссылка могла быть добавлена дважды (хаб + штатный раздел, http/https): убираем все записи */
        var keys = {}; keys[p.id] = 1; keys[keyOf(v.url)] = 1; keys[keyOf(p.url)] = 1;
        (p.mirrors || []).forEach(function (m) { keys[keyOf(m)] = 1; });
        var same = [];
        try { Lampa.Plugins.get().forEach(function (x) { if (x && x.url && keys[keyOf(x.url)]) same.push(x); }); } catch (e) { /* ignore */ }
        if (v.local && same.indexOf(v.local) < 0) same.push(v.local);
        same.forEach(function (x) { Lampa.Plugins.remove(x); });
        var fin = function (msg) {
            dirty();
            logEvent('removed', p);
            noty(msg);
            if (page) page.rebuild(true);   /* the card leaves «Установленные» at once */
            done && done();
        };
        if (!v.cub) return fin('Удалён: ' + p.name + '. Перезагрузите Lampa, чтобы он перестал работать');
        /* из аккаунта CUB: список account_plugins обновляется только после ответа сервера */
        var gone = function () {
            var id = v.cub.id;
            lset('account_plugins', cubAll().filter(function (c) { return c.id !== id; }));
            fin('Удалён и из аккаунта CUB: ' + p.name + '. Перезагрузите Lampa, чтобы он перестал работать');
        };
        var fail = function () {
            if (v.cub.status) {
                v.cub.status = 0;
                try { Lampa.Account.Api.pluginToggle(v.cub, 0); } catch (e) { /* offline */ }
                lset('account_plugins', cubAll());
            }
            fin('Не удалось удалить из CUB' + (v.local ? '' : ' (нет связи или другой тип записи)') + ': плагин выключен, удалить его можно на cub.red/plugins');
        };
        try {
            if (v.cub.author) return fail();   /* «extensions» из каталога CUB: удаление ими не проверено */
            Lampa.Account.Api.load('plugins/remove', {}, { id: v.cub.id }).then(function (r) { if (r && r.secuses) gone(); else fail(); }, fail);
        } catch (e) { fail(); }
    }
    /* who loads a «connected» plugin: the installed plugin whose code mentions its address (a loader bundle such as skaz.tv/tv.js).
       Bodies are fetched once per session, only when a connected plugin's window is opened */
    var LOADER_BODY = {};
    function ldName(e) { return e.v.name || keyOf(e.v.url).replace(/\?.*$/, ''); }
    function findLoaders(p, cb) {
        var inst = installedMap(), seen = {}, list = [];
        Object.keys(inst).forEach(function (k) { var v = inst[k]; if (v.status && !isHub(v.url) && !seen[v.url]) { seen[v.url] = 1; list.push({ key: k, v: v }); } });
        var k0 = keyOf(p.url), host = k0.split('/')[0], file = k0.split('/').pop().split('?')[0], out = [];
        function has(b) { return b.indexOf(k0) >= 0 || b.indexOf(p.url.replace(/^https?:\/\//, '').split('?')[0]) >= 0 || (file.length > 5 && b.indexOf(host) >= 0 && b.indexOf(file) >= 0); }
        var n = 0;
        if (!list.length) return cb(out);
        list.forEach(function (e) {
            function got(b) { if (b && has(b)) out.push(e); if (++n === list.length) cb(out); }
            /* fetch it the way Lampa did (with its query: some servers answer per user, e.g. skaz.tv returns an empty stub otherwise) */
            var u = loadedMap()[e.key] || e.v.url;
            if (LOADER_BODY[u] != null) return got(LOADER_BODY[u]);
            http(u, { timeout: 12000 }, function (b) { LOADER_BODY[u] = b; got(b); }, function () { LOADER_BODY[u] = ''; got(''); });
        });
    }
    function toggle(p, done) {
        var v = installedMap()[p.id];
        if (!v) return done && done();
        var st = v.status ? 0 : 1;
        touch(p.id);
        if (v.local) { v.local.status = st; Lampa.Plugins.save(); }
        if (v.cub) {
            v.cub.status = st;
            try { Lampa.Account.Api.pluginToggle(v.cub, st); } catch (e) { /* offline */ }
            lset('account_plugins', cubAll());
        }
        if (st) { try { Lampa.Plugins.push(v.local || v.cub); } catch (e) { /* loads on next start */ } }
        dirty();
        logEvent(st ? 'enabled' : 'disabled', p);
        noty((st ? 'Включён: ' : 'Выключен: ') + p.name + (st ? '' : '. Нужна перезагрузка'));
        done && done();
    }

    /* ------------------------------------------------------------------ refresh (stores + GitHub + probes) */
    var refreshing = false;

    /* Ход обновления: этап, сколько из скольких, что сейчас и общий процент. Живёт вне страницы,
       так что фоновое автообновление тоже видно, если открыть хаб посреди него. */
    var prog = null, progNode = null;
    /* доли этапов в общей полосе: магазины, поиск в GitHub, разбор репозиториев, проверка установленных */
    var PROG_SPAN = { stores: [0, 30], search: [30, 40], repos: [40, 85], probe: [85, 100] };
    function setProg(stage, title, done, total, what) {
        var sp = PROG_SPAN[stage] || [0, 100], f = total ? Math.min(done / total, 1) : 1;
        prog = { stage: stage, title: title, done: done, total: total, what: what || '', pct: Math.round(sp[0] + (sp[1] - sp[0]) * f) };
        syncProg();
    }
    function progSub() {
        if (!prog) return null;
        return prog.title + (prog.total ? ' ' + prog.done + '/' + prog.total : '') + (prog.what ? ' · ' + prog.what : '');
    }
    function syncProg() {
        if (!progNode) return;
        var sub = progNode.querySelector('.hub-act__sub'), bar = progNode.querySelector('.hub-prog i');
        if (prog) {
            if (progNode.className.indexOf(' hub-act--busy') < 0) progNode.className += ' hub-act--busy';
            sub.textContent = progSub();
            if (bar) bar.style.width = prog.pct + '%';
        } else {
            progNode.className = progNode.className.replace(' hub-act--busy', '');
            sub.textContent = progNode.idleSub || '';
            if (bar) bar.style.width = '0';
        }
    }

    /* step(done, total, item) вызывается после каждого обработанного элемента */
    function queue(items, worker, parallel, done, step) {
        var i = 0, active = 0, finished = false, count = 0;
        function next() {
            if (finished) return;
            if (i >= items.length && active === 0) { finished = true; return done(); }
            while (active < parallel && i < items.length) {
                (function (it) { active++; worker(it, function () { active--; count++; if (step) step(count, items.length, it); next(); }); })(items[i++]);
            }
        }
        next();
    }

    function refresh(opt, finish) {
        if (seedState !== 2) return withSeed(function () { refresh(opt, finish); }, opt && opt.quiet);
        opt = opt || {};
        if (refreshing) return finish && finish('busy');
        refreshing = true;
        var set = settings(), c = cache(), before = {}, report = [];
        buildCatalog().forEach(function (p) { before[p.id] = p; });
        var stores = STORES.concat((set.stores || []).map(function (u, i) { return { name: 'custom' + (i + 1), url: u, kind: /\.json(\?|$)/.test(u) ? 'json' : 'auto' }; }));
        var fresh = {}, sigEvs = [];

        function stage1(cb) {
            var bad = 0;
            setProg('stores', 'Магазины', 0, stores.length, stores.map(function (s) { return s.name; }).join(', '));
            queue(stores, function (s, next) {
                http(s.url, { timeout: 20000 }, function (text) {
                    var recs = [];
                    try {
                        if (s.kind === 'json') recs = parseJsonStore(s.name, JSON.parse(text));
                        else if (s.kind === 'bylampa') recs = parseBylampa(s.name, text);
                        else if (s.kind === 'lampaguide') recs = parseLampaguide(s.name, text);
                        else {
                            try { recs = parseJsonStore(s.name, JSON.parse(text)); } catch (e) {
                                var m = text.match(/store\s*:\s*['"]([^'"]+)['"]/);   // store.js that opens Extensions.show({store})
                                if (m) { s.follow = m[1]; } else recs = parseBylampa(s.name, text);
                            }
                        }
                    } catch (e) { c.sources[s.name] = { ok: false, ts: Date.now(), err: 'parse' }; return next(); }
                    /* an empty answer is a failure: the store's records from the last good refresh stay (fresh[name] unset) */
                    var EMPTY = 'пустой ответ';
                    if (s.follow) {
                        return http(s.follow, { timeout: 20000 }, function (t2) {
                            try {
                                recs = parseJsonStore(s.name, JSON.parse(t2));
                                if (recs.length) { fresh[s.name] = recs; c.sources[s.name] = { ok: true, ts: Date.now(), count: recs.length }; }
                                else c.sources[s.name] = { ok: false, ts: Date.now(), err: EMPTY };
                            } catch (e) { c.sources[s.name] = { ok: false, ts: Date.now(), err: 'parse' }; }
                            next();
                        }, function () { c.sources[s.name] = { ok: false, ts: Date.now(), err: 'network' }; next(); });
                    }
                    if (!recs.length) { c.sources[s.name] = { ok: false, ts: Date.now(), err: EMPTY }; return next(); }
                    fresh[s.name] = recs; c.sources[s.name] = { ok: true, ts: Date.now(), count: recs.length };
                    next();
                }, function (e) { c.sources[s.name] = { ok: false, ts: Date.now(), err: e && e.status ? 'HTTP ' + e.status : 'недоступен' }; next(); });
            }, 3, cb, function (n, t, s) {
                var r = c.sources[s.name];
                if (r && !r.ok) bad++;
                setProg('stores', 'Магазины', n, t, s.name + (r && r.ok ? ' ✓ ' + r.count : ' ✕') + (bad ? ' · недоступно ' + bad : ''));
            });
        }

        function stage2(cb) {   // GitHub discovery
            if (!set.github || opt.bg) return cb();   /* background refresh: stores only */
            var hd = { 'Accept': 'application/vnd.github+json' };
            if (set.token) hd.Authorization = 'Bearer ' + set.token;
            var repos = {}, limited = false, qFail = 0;
            var queries = GH_QUERIES.concat(set.query ? [set.query] : []);
            setProg('search', 'Поиск в GitHub', 0, queries.length, queries[0]);
            queue(queries, function (q, next) {
                if (limited) return next();
                httpJSON('https://api.github.com/search/repositories?per_page=30&sort=updated&q=' + encodeURIComponent(q), { headers: hd, nofallback: true }, function (d) {
                    (d.items || []).forEach(function (r) { if (!r.fork && !r.archived && r.full_name.toLowerCase() !== HUB_REPO) repos[r.full_name] = r; });
                    next();
                }, function (e) { if (e && e.rate) limited = true; qFail++; next(); });
            }, 1, function () {
                var names = Object.keys(repos).filter(function (n) { return c.gh.repos[n] !== repos[n].pushed_at; }).slice(0, opt.deep ? 40 : 12);
                var found = [];
                var known = {}; buildCatalog().forEach(function (p) { known[p.id] = 1; });
                setProg('repos', 'Репозитории GitHub', 0, names.length, names.length ? names[0] : 'новых нет');
                queue(names, function (n, next) {
                    var r = repos[n], br = r.default_branch || 'main';
                    httpJSON('https://data.jsdelivr.com/v1/package/gh/' + n + '@' + br + '/flat', {}, function (d) {
                        /* a file that failed for a transient reason (network, rate limit, 5xx): the repo is not marked checked, the next refresh retries it */
                        var netErr = false;
                        var cands = (d.files || []).filter(function (f) { return /\.js$/.test(f.name) && !/\.min\.js$/.test(f.name) && f.name.indexOf('node_modules') < 0 && f.size > 400 && f.size < 800000; }).slice(0, 8);
                        queue(cands, function (f, n2) {
                            var path = f.name.replace(/^\//, '');
                            /* a user/org site repo (<owner>.github.io) is served from the root, not from /<repo>/ */
                            var own = r.owner.login.toLowerCase(), site = r.name.toLowerCase() === own + '.github.io';
                            var url = r.has_pages ? 'https://' + own + '.github.io/' + (site ? '' : r.name + '/') + path : 'https://cdn.jsdelivr.net/gh/' + n + '@' + br + '/' + path;
                            var k = keyOf(url);
                            if (known[k] || c.gh.rejected[k]) return n2();
                            http(url, { timeout: 15000 }, function (body, h) {
                                if (!/Lampa\.(Plugin|Listener|Template|Settings|SettingsApi|Component|Manifest|Utils|Storage)/.test(body)) { c.gh.rejected[k] = today(); return n2(); }
                                var info = parseScript(body, h);
                                c.probe[k] = info;
                                found.push({ url: url, name: path.split('/').pop().replace(/\.js$/, ''), source: 'github', author: '@' + r.owner.login, descr: r.description || info.descr_parsed,
                                    version: info.ver_parsed, group: GH_GROUP, repo: n, stars: r.stargazers_count, pushed: (r.pushed_at || '').slice(0, 10),
                                    created: (r.created_at || '').slice(0, 10), topics: r.topics, license: r.license && r.license.spdx_id, homepage: r.html_url, found: true });
                                n2();
                            }, function (e) { var st = e && e.status; if (!st || e.rate || st >= 500) netErr = true; n2(); });
                        }, 3, function () { if (!netErr) c.gh.repos[n] = r.pushed_at; next(); });
                    }, function () { next(); });
                }, 2, function () {
                    fresh.github = (fresh.github || []).concat(found);
                    c.sources.github = limited || qFail === queries.length ? { ok: false, ts: Date.now(), count: found.length, err: limited ? 'лимит запросов GitHub' : 'недоступен' }
                        : { ok: true, ts: Date.now(), count: found.length };
                    cb();
                }, function (k, t, n) {
                    setProg('repos', 'Репозитории GitHub', k, t, n + ' · найдено плагинов ' + found.length);
                });
            }, function (k, t, q) {
                setProg('search', 'Поиск в GitHub', k, t, limited ? 'лимит запросов GitHub исчерпан' : 'репозиториев ' + Object.keys(repos).length);
            });
        }

        function stage3(cb) {   // probe installed plugins: version + last-modified
            if (opt.bg) return cb();
            var inst = installedMap(), list = buildCatalog().filter(function (p) { return inst[p.id]; });
            setProg('probe', 'Проверка установленных', 0, list.length, list.length ? '' : 'нет установленных');
            queue(list, function (p, next) {
                http(p.url, { timeout: 12000 }, function (body, h) { c.probe[p.id] = parseScript(body, h); seeBody(p, body, sigEvs); next(); }, function () { next(); });
            }, 3, function () { sigSave(); cb(); }, function (n, t, p) { setProg('probe', 'Проверка установленных', n, t, p.name); });
        }

        /* a background refresh merges the catalog (a heavy sync step) only while the user is not scrolling the hub */
        function whenIdle(fn) {
            var idle = page ? Date.now() - (page.touched || 0) : 1e9;
            if (opt.bg && idle < 2500) return setTimeout(function () { whenIdle(fn); }, 2550 - idle);
            fn();
        }
        stage1(function () {
            stage2(function () {
                stage3(function () { whenIdle(function () {
                    // keep previously found github items, replace per-source raw sets from stores
                    var keepGh = c.raw.filter(function (r) { return r.source === 'github'; });
                    var raw = [];
                    each(fresh, function (recs, name) { if (name !== 'github') raw = raw.concat(recs); });
                    STORES.concat((set.stores || []).map(function (u, i) { return { name: 'custom' + (i + 1) }; })).forEach(function (s) {
                        if (!fresh[s.name]) raw = raw.concat(c.raw.filter(function (r) { return r.source === s.name; }));
                    });
                    c.raw = raw.concat(keepGh, fresh.github || []);
                    c.ts = Date.now();
                    saveCache(c);
                    var after = buildCatalog(), nNew = 0, nUpd = 0, vers = ls('lampa_hub_versions', {}), evs = sigEvs;
                    after.forEach(function (p) {
                        if (!before[p.id] && SEED) { nNew++; evs.push(['new', p]); }
                        var pv = vers[p.id];
                        if (p.version) {
                            if (pv && pv !== p.version) { nUpd++; evs.push(['updated', p, { from: pv, to: p.version }]); }
                            vers[p.id] = p.version;
                        }
                    });
                    logEvents(evs);
                    lset('lampa_hub_versions', vers);
                    refreshing = false; prog = null; syncProg();
                    var ok = 0, bad = 0; each(c.sources, function (s) { if (s.ok) ok++; else bad++; });
                    finish && finish(null, { total: after.length, nNew: nNew, nUpd: nUpd, ok: ok, bad: bad });
                }); });
            });
        });
    }

    /* ------------------------------------------------------------------ UI: page in the look of Lampa's official "Расширения" */
    var CSS = '' +
        '.hub-card .extensions__item-author{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}' +
        '.hub-card .extensions__item-name{overflow:hidden;text-overflow:ellipsis}' +
        '.hub-card .extensions__item-descr{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;min-height:3em;margin-top:.5em;opacity:.8}' +
        '.hub-card .extensions__item-body{position:relative}' +
        '.hub-card .hub-shot{position:absolute;left:0;top:0;width:100%;height:100%;object-fit:cover;opacity:0;transition:opacity .3s;border-radius:inherit}.hub-card .hub-shot.loaded{opacity:1}' +
        '.hub-imagebox--shot .extensions__item-icon{display:none}' +
        '.hub-card .extensions__item-author{padding-right:6em}' +
        '.hub-card .extensions__item-footer{flex-wrap:wrap;margin-top:auto;padding-top:.6em;min-height:2.2em;align-items:center}' +
        '.hub-card .hub-meta{font-size:.78em;color:#8D8D8D;margin-top:.5em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}' +
        '.hub-card .hub-meta b{color:#ffd666;font-weight:600;margin-right:.7em}' +
        '.hub-card .hub-url{font-size:.78em;color:#8D8D8D;opacity:.75;margin-top:.3em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}' +
        '.hub-card .hub-url{display:flex;align-items:center}' +
        '.hub-card .hub-url span{overflow:hidden;text-overflow:ellipsis}' +
        '.hub-fav{width:1.1em;height:1.1em;margin-right:.45em;flex-shrink:0;border-radius:.2em}' +
        '.hub-card .hub-flags{font-size:.78em;margin-top:.3em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}' +
        '.hub-flags span{margin-right:.8em}.hub-flag--ok{color:#6DCE4B}.hub-flag--warn{color:#ffd016}.hub-flag--risk{color:#ff6e6e}' +
        '.hub-rd{padding:.7em 1em;margin:.4em 0;border-radius:.4em;background-color:rgba(255,255,255,.04);line-height:1.45}' +
        '.hub-rd.focus{background-color:rgba(255,255,255,.14)}' +
        '.hub-rd__t{font-weight:600;margin-bottom:.4em}.hub-rd__l{margin:.15em 0;word-break:break-word}.hub-rd__k{color:#8D8D8D}' +
        '.hub-rd__note{font-size:.85em;color:#8D8D8D}' +
        '.hub-md .hub-md__i{margin:.45em 0;word-break:break-word}' +
        '.hub-md .hub-md__i.focus,.hub-md .hub-md__i.hover{background:none;box-shadow:none;outline:none}' +
        '.hub-md__h1{font-size:1.5em;font-weight:700;margin-top:.9em!important}.hub-md__h2{font-size:1.25em;font-weight:700;margin-top:.8em!important}.hub-md__h3{font-size:1.08em;font-weight:600;margin-top:.7em!important}' +
        '.hub-md__li{margin-top:.2em!important;margin-bottom:.2em!important}.hub-md__n{color:#8D8D8D}' +
        '.hub-md__q{border-left:.2em solid rgba(255,255,255,.25);padding-left:.8em;opacity:.8}' +
        '.hub-md__row{font-size:.9em;opacity:.9}' +
        '.hub-md__code{font-family:monospace;font-size:.85em;white-space:pre-wrap;word-break:break-all;background:rgba(0,0,0,.3);border-radius:.3em;padding:.6em .8em}' +
        '.hub-md code{font-family:monospace;font-size:.9em;background:rgba(0,0,0,.3);border-radius:.25em;padding:.05em .35em}' +
        '.hub-md__a{text-decoration:underline;opacity:.9}' +
        '.hub-md--text .hub-md__p{white-space:pre-line}.hub-md--text .hub-md__i:first-child{margin-top:0!important}' +
        '.hub-md--text .hub-md__h3{font-size:1em;margin-top:.6em!important}' +
        '.hub-btns{display:flex;flex-wrap:wrap;margin-bottom:.6em}' +
        '.hub-badge{position:absolute;top:0;right:0;background-color:rgba(0,0,0,.18);border-radius:.3em;padding:.3em .4em .4em;font-size:.78em}' +
        '.hub-badge__upd{display:inline-block;color:#ffd016;margin-right:.3em;vertical-align:-.12em;line-height:0}.hub-badge__upd svg{width:1.15em;height:1.15em;display:block}' +
        '.hub-badge--free{color:#6DCE4B}.hub-badge--shareware{color:#ffd016}.hub-badge--paid{color:#8D8D8D}.hub-badge--bad{color:#ff9d6e}' +
        '.hub-card .extensions__item-footer .extensions__item-included{position:static;width:1.2em;height:1.2em;padding-top:.24em;margin:0 .5em 0 0;flex-shrink:0;background-color:rgba(0,0,0,.18)}' +
        '.hub-card .extensions__item-proto{margin-right:.5em;flex-shrink:0;line-height:0}' +
        '.hub-state{display:flex;align-items:center;min-width:0}' +
        '.hub-state .extensions__item-check,.hub-state .extensions__item-error{margin-right:.5em;flex-shrink:0}' +
        '.hub-state .extensions__item-code{margin-right:.5em;font-size:.78em;white-space:nowrap}' +
        '.hub-state .extensions__item-status{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}' +
        '.hub-wrap{display:flex;flex:1;min-height:0}' +
        '.hub-side{width:19em;flex-shrink:0;display:flex;flex-direction:column;box-sizing:border-box;padding:1.5em 0 0 1.2em}' +
        '.hub-side__head{position:relative;padding:0 1.2em 1em 1.1em}' +
        '.hub-side__head .head-backward{position:absolute;left:0;top:0;margin:0;padding:0}.hub-side__head .head-backward__title{display:none}' +
        'body.mouse--controll .hub-side__head,body.true--mobile .hub-side__head{padding-left:4em}' +
        '.hub-side__title{font-size:1.5em;font-weight:700;line-height:1.2}' +
        '.hub-side__sub{color:#8D8D8D;font-size:.84em;margin-top:.3em}' +
        '.hub-side__body{flex:1;min-height:0;position:relative}' +
        '.hub-main{flex:1;min-width:0;display:flex;flex-direction:column;box-sizing:border-box;padding:1.5em 1.2em 0 1.2em}' +
        '.hub-main__head{display:flex;align-items:baseline;justify-content:space-between;padding:0 .6em .9em}' +
        '.hub-main__title{font-size:2em;font-weight:700;line-height:1.2;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}' +
        '.hub-main__pos{font-size:1.35em;color:#8D8D8D;white-space:nowrap;margin-left:1em;font-variant-numeric:tabular-nums}.hub-main__pos b{color:#fff;font-weight:600}' +
        '.hub-main__body{flex:1;min-height:0;position:relative}' +
        '.hub-side__body .scroll,.hub-main__body .scroll{height:100%}' +
        '.hub-mi{display:flex;align-items:center;justify-content:space-between;padding:.75em 1.1em;border-radius:1em;color:#fff;margin-right:.8em}' +
        '.hub-mi+.hub-mi{margin-top:.1em}' +
        '.hub-mi__t{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}' +
        '.hub-mi__n{color:#8D8D8D;font-size:.84em;margin-left:.8em;flex-shrink:0;font-variant-numeric:tabular-nums}' +
        '.hub-mi--on:not(.focus){background:rgba(255,255,255,.12)}' +
        '.hub-mi.focus,.hub-mi.hover{background:#fff;color:#000}.hub-mi.focus .hub-mi__n,.hub-mi.hover .hub-mi__n{color:rgba(0,0,0,.55)}' +
        '.hub-mi--act{flex-direction:column;align-items:flex-start;justify-content:center}' +
        '.hub-mi--act.hub-act--n{flex-direction:row;align-items:center;justify-content:space-between}' +
        '.hub-act__sub{display:none;font-size:.8em;color:#8D8D8D;line-height:1.35;margin-top:.15em}' +
        '.hub-act--show .hub-act__sub,.hub-act--pending .hub-act__sub,.hub-act--busy .hub-act__sub{display:block}' +
        '.hub-mi.focus .hub-act__sub{color:rgba(0,0,0,.6)}' +
        '.hub-act--pending:not(.focus){background:rgba(76,175,80,.25)}.hub-act--pending:not(.focus) .hub-act__sub{color:#fff}' +
        '.hub-prog{width:100%;height:.25em;margin-top:.5em;border-radius:.2em;background:rgba(255,255,255,.12);overflow:hidden;display:none}' +
        '.hub-prog i{display:block;height:100%;width:0;background:#4caf50;transition:width .3s}' +
        '.hub-act--busy .hub-prog{display:block}' +
        '.hub-act--busy .hub-act__sub{color:#fff;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;word-break:break-word}' +
        '.hub-side__cap{color:#8D8D8D;font-size:.8em;padding:0 1.1em .3em;text-transform:uppercase;letter-spacing:.06em}' +
        '.hub-sep{height:1px;background:rgba(255,255,255,.1);margin:.7em 1.1em .7em 1.1em}' +
        '.hub-grid{display:flex;flex-wrap:wrap;padding:.6em .6em 2em}' +
        '.hub-grid>.hub-card,.hub-grid>.hub-tile{width:calc(25% - 1.1em);margin:0 1.1em 1.1em 0}' +
        '@supports (display:grid){.hub-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(17em,1fr));gap:1.1em}.hub-grid>.hub-card,.hub-grid>.hub-tile{width:auto;margin:0}}' +
        '.hub-grid .hub-card,.hub-grid .hub-tile{min-width:0;box-sizing:border-box}.hub-grid>.extensions__item+.extensions__item,.hub-grid>.hub-card,.hub-grid>.hub-tile{margin-left:0!important}.hub-grid .hub-card.focus::after,.hub-grid .hub-tile.focus::after{top:-3px;left:-3px;right:-3px;bottom:-3px;border-width:3px}' +
        '.hub-grid .hub-card{min-height:11em}.hub-grid .hub-card .hub-url{display:none}' +
        '.hub-tile{flex-direction:column;text-align:center;min-height:11em}' +
        '.hub-tile__title{font-size:1.2em;margin-bottom:.4em}.hub-tile__sub{font-size:.84em;color:#8D8D8D;line-height:1.4}' +
        '.hub-empty{grid-column:1/-1;width:100%;padding:2em 1em;color:#8D8D8D;line-height:1.5;max-width:28em}' +
        '.hub-sentinel{height:1px}' +
        '@media (max-width:640px){.hub-side{width:12em}.hub-main__title{font-size:1.4em}.hub-grid>.hub-card,.hub-grid>.hub-tile{width:calc(100% - 1.1em)}}' +
        '.hub-dlabel{color:#8D8D8D;font-size:.85em;margin-right:.5em}' +
        '.hub-pic{display:block;max-width:100%;max-height:14em;margin:.4em 0 .6em;border-radius:.4em}' +
        '.hub-pic--own{width:100%;height:auto;max-height:60vh;object-fit:contain;background:rgba(0,0,0,.25)}' +
        '.hub-pic--own.hub-pic--nofit{width:auto;margin-left:auto;margin-right:auto}' +
        '.hub-rd--rows>.selector{border-radius:.3em;margin:0 -.3em;padding:0 .3em}.hub-rd--rows>.selector.focus{background-color:rgba(255,255,255,.1)}' +
        '.hub-md--text .hub-md__i.selector{border-radius:.3em}.hub-md--text .hub-md__i.selector.focus{background-color:rgba(255,255,255,.1)}';
    /* old WebViews (Android 4.4, older Tizen / webOS) have no object-fit: an <img> there is stretched to its box */
    var OBJ_FIT = 'objectFit' in document.documentElement.style;

    function injectCss() {
        if (document.getElementById('lampa-hub-css')) return;
        var st = document.createElement('style'); st.id = 'lampa-hub-css'; st.textContent = CSS; document.head.appendChild(st);
    }

    function newIdsMap() {
        var m = {}, lim = Date.now() - 14 * 864e5;
        history().forEach(function (h) { if (h.type === 'new' && h.ts > lim) m[h.id] = 1; });
        return m;
    }
    function ownerOf(p) {
        if (p.repo) return p.repo.split('/')[0];
        var u = p.url || '', m = u.match(/^https?:\/\/([^\/.]+)\.github\.io\//i);
        if (m) return m[1];
        m = u.match(/(?:raw\.githubusercontent\.com|cdn\.jsdelivr\.net\/gh|github\.com)\/([^\/@]+)\//i);
        return m ? m[1] : null;
    }
    function hueOf(s) { var h = 0; s = s || ''; for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0; return Math.abs(h) % 360; }
    function authorOf(p) { var a = p.author; if (a) return a.charAt(0) === '@' ? a : '@' + a; return p.sources && p.sources[0] ? p.sources[0] : ''; }
    function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }

    var LOCK_SVG = '<svg width="21" height="30" viewBox="0 0 21 30" fill="none" xmlns="http://www.w3.org/2000/svg"><circle cx="10.5" cy="8.5" r="7" stroke="currentColor" stroke-width="3"/><rect y="9" width="21" height="21" rx="4" fill="currentColor"/></svg>';
    function shortUrl(u) { u = (u + '').replace(/^[a-z]+:\/\//i, '').replace(/^www\./i, '').replace(/[?#].*$/, ''); return u.length > 44 ? u.slice(0, 43) + '…' : u; }

    /* status line of a card: loader -> "200 Рабочий" / "500 Плагин не подтверждён" / "404 Ошибка"; red "!" = Lampa failed to load it */
    function stateLine(card, o) {
        var line = el('div', 'hub-state'), started = false;
        function show(r) {
            line.innerHTML = '';
            if (loadFailed(o.statusUrl)) { var bad = el('div', 'extensions__item-error'); bad.title = 'Lampa не смогла загрузить плагин'; line.appendChild(bad); }
            line.appendChild(el('div', 'extensions__item-code ' + (r.ok === 1 ? 'success' : r.ok === 2 ? 'yellow' : 'error'), r.code));
            line.appendChild(el('div', 'extensions__item-status', r.txt));
        }
        function start() {
            if (started) return; started = true;
            var hit = statFresh(o.statusUrl);
            if (hit) return show(hit);
            /* not installed: the build already downloaded it, no request (and no user IP) to a third-party host */
            if (!(o.live && o.live())) return show(probeStat(o.probe));
            line.appendChild(el('div', 'extensions__item-check'));
            statCheck(o.statusUrl, o.probe, show, o.plug);
        }
        card.addEventListener('visible', start);
        card.addEventListener('hover:focus', start);
        return line;
    }

    /* card skeleton shared by plugin / history cards */
    function baseCard(o) {
        var c = el('div', 'extensions__item extensions__item--store hub-card selector layer--visible layer--render');
        var box = el('div', 'extensions__item-imagebox'), h = hueOf(o.seed || o.name);
        var stops = 'hsla(' + h + ',60%,48%,.6) 0%, hsla(' + h + ',60%,48%,.25) 45%, hsla(' + h + ',60%,48%,.06) 100%';
        box.style.backgroundImage = 'radial-gradient(ellipse farthest-corner at center, ' + stops + ')';
        var letter = el('div', 'extensions__item-letter', (o.name || '?').trim().slice(0, 1).toUpperCase());
        box.appendChild(letter);
        /* images get their src only when Lampa reports the card on screen (Layer.visible -> 'visible', as its own
           extension cards do) or when it gets focus; hundreds of cards no longer fetch avatars / shots / favicons at once */
        var lazy = [];
        /* the plugin's picture (its own, else the repo cover) fills the card's top area, the same size as the avatar box */
        if (o.img) {
            var shot = el('img', 'hub-shot');
            shot.onload = function () { shot.className += ' loaded'; letter.style.display = 'none'; box.className += ' hub-imagebox--shot'; };
            shot.onerror = function () { shot.style.display = 'none'; };
            lazy.push([shot, o.img]);
            box.appendChild(shot);
        }
        if (o.avatar) {
            var img = el('img', 'extensions__item-icon');
            img.onload = function () { img.className += ' loaded'; letter.style.display = 'none'; };
            img.onerror = function () { img.style.display = 'none'; };
            lazy.push([img, 'https://avatars.githubusercontent.com/' + encodeURIComponent(o.avatar) + '?s=64']);
            box.appendChild(img);
        }
        var body = el('div', 'extensions__item-body');
        if (o.badge) { var bd = body.appendChild(el('div')); fillBadge(bd, o.badge); }
        body.appendChild(el('div', 'extensions__item-author', o.author || ''));
        body.appendChild(el('div', 'extensions__item-name', o.name));
        if (o.descr) {
            var de = el('div', 'extensions__item-descr');
            /* dlabel: where the text comes from when it is not the plugin's own description («автоописание») */
            if (o.dlabel) de.appendChild(el('span', 'hub-dlabel', o.dlabel));
            de.appendChild(document.createTextNode(clip(o.descr, 150)));
            body.appendChild(de);
        }
        var meta = el('div', 'hub-meta');
        if (o.stars) meta.appendChild(el('b', '', '★ ' + o.stars));
        meta.appendChild(document.createTextNode([o.version ? 'v' + o.version : '', o.date || ''].filter(Boolean).join(' · ')));
        if (meta.textContent) body.appendChild(meta);
        if (o.statusUrl) {
            var ur = el('div', 'hub-url');
            ur.appendChild(fav(o.domain || (o.statusUrl.split('/')[2] || ''), lazy));
            ur.appendChild(el('span', '', shortUrl(o.statusUrl)));
            body.appendChild(ur);
        }
        var fl = el('div', 'hub-flags');
        if (o.trusted) fl.appendChild(el('span', 'hub-flag--ok', '✔ Доверенный'));
        if (o.scan) { var sh = SCAN_SHORT[o.scan.v]; if (sh) fl.appendChild(el('span', 'hub-flag--' + o.scan.v, sh)); }
        if (fl.firstChild) body.appendChild(fl);
        var foot = el('div', 'extensions__item-footer');
        if (o.check) foot.appendChild(el('div', 'extensions__item-included'));
        if (o.statusUrl) {
            var lock = el('div', 'extensions__item-proto protocol-' + (/^https:/i.test(o.statusUrl) ? 'https' : 'http'));
            lock.innerHTML = LOCK_SVG; foot.appendChild(lock);
            foot.appendChild(stateLine(c, o));
        }
        body.appendChild(foot);
        c.appendChild(box); c.appendChild(body);
        function loadImgs() { var l = lazy; lazy = []; l.forEach(function (x) { x[0].src = x[1]; }); }
        if (!(Lampa.Layer && Lampa.Layer.visible)) loadImgs();   /* no visibility events in this Lampa: load at once */
        else { c.addEventListener('visible', loadImgs); c.addEventListener('hover:focus', loadImgs); }
        return c;
    }

    /* Живые карточки плагинов: после установки/удаления/переключения обновляются на месте, без перестройки страницы */
    var cards = {};
    /* installed and changed since: the code hash seen on the device changed (main signal), or, when the hub knows
       the install date, the file got newer than it; only for 14 days. p.updated may be the repo push date, hence no date rule without an install date */
    function updatedSince(p, it) {
        var lim = Date.now() - 14 * 864e5, r = sigAll()[p.id], at = it && it[p.id] || 0;
        if (r && r.ch > lim && r.ch > at) return true;
        return !!(at && p.updated && p.updated > new Date(at).toISOString().slice(0, 10) && new Date(p.updated).getTime() > lim);
    }
    function badgeOf(p, v, ctx) {
        if (isBlocked(p.url)) return ['Заблокирован Lampa', 'bad'];
        /* an update is an icon next to the state, it never replaces the state */
        if (v) return [!v.status ? 'Выключен' : 'Установлен', !v.status ? 'bad' : 'free', updatedSince(p, ctx.it)];
        if (isLoaded(p)) return ['Подключён', 'free'];
        if (ctx.nw[p.id]) return ['Новое', 'shareware'];
        if (p.found) return ['GitHub', 'paid'];
        return null;
    }
    var UPD_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="currentColor" d="M12 4V1L8 5l4 4V6a6 6 0 0 1 6 6c0 1-.25 1.97-.7 2.8l1.46 1.46A8 8 0 0 0 20 12a8 8 0 0 0-8-8m0 14a6 6 0 0 1-6-6c0-1 .25-1.97.7-2.8L5.24 7.74A8 8 0 0 0 4 12a8 8 0 0 0 8 8v3l4-4l-4-4z"/></svg>';
    /* badge = [text, color class, updated]: the text, plus the «updated» icon in front of it when the plugin changed since it was installed */
    function fillBadge(b, badge) {
        b.className = 'hub-badge hub-badge--' + badge[1];
        b.textContent = '';
        if (badge[2]) { var i = el('span', 'hub-badge__upd'); i.innerHTML = UPD_SVG; i.title = 'Обновлён'; b.appendChild(i); }
        b.appendChild(document.createTextNode(badge[0]));
    }
    function decorate(c, p, v, ctx) {
        var body = c.querySelector('.extensions__item-body'), foot = c.querySelector('.extensions__item-footer');
        var b = body.querySelector('.hub-badge'), badge = badgeOf(p, v, ctx);
        if (!badge) { if (b) b.parentNode.removeChild(b); }
        else {
            if (!b) { b = el('div'); body.insertBefore(b, body.firstChild); }
            fillBadge(b, badge);
        }
        var ch = foot.querySelector('.extensions__item-included'), on = !!(v && v.status);
        if (on && !ch) foot.insertBefore(el('div', 'extensions__item-included'), foot.firstChild);
        else if (!on && ch) foot.removeChild(ch);
        var tag = c.querySelector('.extensions__cub');
        if (v && v.cub && !tag) c.appendChild(el('div', 'extensions__cub', 'CUB'));
        else if (!(v && v.cub) && tag) c.removeChild(tag);
    }
    function refreshCards(id) {
        var inst = installedMap(), it = instDates();   /* install dates fresh: the card may just have been (re)installed */
        (id ? [id] : Object.keys(cards)).forEach(function (k) {
            (cards[k] || []).forEach(function (r) { r.ctx.it = it; decorate(r.node, r.p, inst[k], r.ctx); });
        });
    }

    /* first meaningful line of the script's header comment (decoration such as '====' / '!' skipped) */
    function aboutLine(s) {
        var a = (s || '').split('\n');
        for (var i = 0; i < a.length; i++) {
            var t = a[i].replace(/^[\s=*#!\-\u2013\u2014_~\u2022>\/]+|[\s=*#!\-\u2013\u2014_~\u2022]+$/g, '');
            if (/[A-Za-z\u0400-\u04FF]{3}/.test(t)) return t;
        }
        return '';
    }
    /* hints derived by the build from the code; shown only when there is neither descr nor adescr */
    function hintRows(p) {
        var h = p.hints, out = [];
        if (!h || p.descr || p.adescr) return out;
        if (h['in'] && h['in'].length) out.push('Встраивается: ' + h['in'].join(', '));
        if (h.set) out.push('Настройки: ' + h.set);
        return out;
    }
    /* card text: own description (or the original's, labelled, for a copy), else the header comment's first line, else the auto description (labelled), else the code hints */
    function cardDescr(p) {
        if (p.descr) return p.dsrc === 'twin' ? [p.descr, 'с оригинала'] : [p.descr];
        var a = aboutLine(p.about);
        if (a) return [a];
        if (p.adescr) return [p.adescr, 'автоописание'];
        return [hintRows(p).join('. ')];
    }
    function pluginCard(p, ctx) {
        var d = cardDescr(p);
        var c = baseCard({ name: p.name, seed: p.id, author: authorOf(p), descr: d[0], dlabel: d[1], stars: p.stars, version: p.version, date: p.updated,
            avatar: ownerOf(p), img: p.img || p.cover, statusUrl: p.url, probe: p.probe, domain: p.domain, trusted: trustedOk(p), scan: p.scan, plug: p,
            live: function () { return !!installedMap()[p.id]; } });
        decorate(c, p, installedMap()[p.id], ctx);
        (cards[p.id] = cards[p.id] || []).push({ node: c, p: p, ctx: ctx });
        c.addEventListener('hover:enter', function () { showDetail(p, pageToggle); });
        c.addEventListener('hover:long', function () { quickMenu(p, pageToggle); });
        return c;
    }
    /* long OK on a card: the card's actions without opening it */
    function quickMenu(p, back) {
        var v = installedMap()[p.id], items = [];
        if (!v) { if (!isBlocked(p.url)) items.push({ title: 'Установить', run: function () { install(p); } }); if (!isBlocked(p.url) && cubLogged()) items.push({ title: 'Установить в CUB', run: function () { installCub(p); } }); }
        else {
            items.push({ title: v.status ? 'Выключить' : 'Включить', run: function () { toggle(p); } });
            if (!v.cub && cubLogged() && !isBlocked(p.url)) items.push({ title: 'Установить в CUB', run: function () { installCub(p); } });
            if (v.local) items.push({ title: 'Удалить', rm: true, run: function () { uninstall(p); } });
        }
        items.push({ title: 'Копировать адрес', run: function () { try { Lampa.Utils.copyTextToClipboard(p.url, function () { noty('Адрес скопирован'); }, function () { noty(p.url); }); } catch (e) { noty(p.url); } } });
        items.push({ title: 'Подробнее', keep: true, run: function () { showDetail(p, back); } });
        Lampa.Select.show({ title: p.name, items: items, onBack: back, onSelect: function (a) {
            if (a.keep) return a.run();
            a.run(); refreshCards(); if (page) page.after(a.rm); syncReload(); back && back();   /* «Установленные» is redrawn only when it is the open row */
        } });
    }

    var HIST_BADGE = { installed: 'free', removed: 'paid', updated: 'shareware', 'new': 'shareware', enabled: 'free', disabled: 'bad', changed: 'bad' };
    function historyCard(e, ctx) {
        var txt = (TYPE_TXT[e.type] || e.type) + (e.extra && e.extra.from ? ': ' + e.extra.from + ' → ' + e.extra.to : '');
        var c = baseCard({ name: e.name, seed: e.id, author: e.date, descr: txt + (e.descr ? ' · ' + e.descr : ''), version: e.version, date: e.updated,
            avatar: ownerOf({ url: e.url }), badge: [TYPE_TXT[e.type] || e.type, HIST_BADGE[e.type] || 'shareware'] });
        c.addEventListener('hover:enter', function () {
            var p = ctx.all.filter(function (x) { return x.id === e.id; })[0] || { id: e.id, name: e.name, url: e.url, version: e.version, descr: e.descr,
                author: e.author, group: e.group, sources: e.sources || [], updated: e.updated };
            showDetail(p, pageToggle);
        });
        return c;
    }

    /* menu entry of an action; childNodes[0]/[1] are the title and the sub text (reload / refresh progress keep them up to date) */
    function actionCard(a) {
        var c = el('div', 'hub-mi hub-mi--act hub-act selector layer--visible layer--render' + (a.show ? ' hub-act--show' : ''));
        if (a.n) {   /* a counter on the right, as in the category rows */
            c.className += ' hub-act--n';
            var tx = c.appendChild(el('div', 'hub-act__txt'));
            tx.appendChild(el('div', 'hub-act__title', a.title));
            tx.appendChild(el('div', 'hub-act__sub', a.sub || ''));
            c.appendChild(el('div', 'hub-mi__n', a.n));
        } else {
            c.appendChild(el('div', 'hub-act__title', a.title));
            c.appendChild(el('div', 'hub-act__sub', a.sub || ''));
        }
        c.addEventListener('hover:enter', function () { a.run(); });
        if (a.id === 'reload') { reloadNode = c; if (a.pending) c.className += ' hub-act--pending'; }
        if (a.id === 'refresh') { c.appendChild(el('div', 'hub-prog')).appendChild(el('i')); c.idleSub = a.sub || ''; progNode = c; syncProg(); }
        return c;
    }
    /* a tile among the cards of the grid («Сбросить поиск») */
    function tileCard(a) {
        var c = el('div', 'extensions__block-add hub-tile selector layer--visible layer--render');
        c.appendChild(el('div', 'hub-tile__title', a.title));
        c.appendChild(el('div', 'hub-tile__sub', a.sub || ''));
        c.addEventListener('hover:enter', function () { a.run(); });
        return c;
    }

    var page = null, lastPos = null;   /* lastPos: row id and card index the hub was closed on */

    function pageToggle() { if (page) page.toggle(); }

    /* доверенные первыми, затем звёзды GitHub, затем свежесть обновления, затем возраст аккаунта автора (старше — выше) */
    function isTrusted(p) { return !isBlocked(p.url) && (p.trusted || (p.sources || []).some(function (s) { return TRUSTED.indexOf(s) >= 0; })); }
    /* risk overrides the trusted source: such a plugin is neither marked nor sorted as trusted */
    function isRisk(p) { return !!(p.scan && p.scan.v === 'risk'); }
    function trustedOk(p) { return isTrusted(p) && !isRisk(p); }
    function riskRank(p) { var v = p.scan && p.scan.v; return v === 'risk' ? 2 : v === 'warn' ? 1 : 0; }
    function cmp(a, b) { return a < b ? -1 : a > b ? 1 : 0; }
    /* a card with some text about what the plugin does sorts above an undescribed one */
    /* «нормальное» описание: не пустое, не ссылка, не «Lampa plugin» / «Плагин для Lampa», не кракозябры, не обрывок из пары слов */
    function goodText(t) {
        t = String(t || '').replace(/https?:\/\/\S+/g, ' ').replace(/\s+/g, ' ').trim();
        if (t.length < 20 || t.split(' ').length < 3) return false;
        if (/^(?:the |a )?(?:lampa|лампа)?\W*(?:plugin|plug-in|плагин|плаг)(?: (?:for|для) (?:lampa|лампы|лампа))?\W*$/i.test(t)) return false;
        if ((t.match(/[ЃЌЏђѓѕќџґєљњћ]/g) || []).length > 1) return false;
        return true;
    }
    /* what a card shows beyond the shared avatar: its own picture and a real description, one point each */
    function described(p) { return (p.img || p.cover ? 1 : 0) + (goodText(p.descr) || goodText(p.adescr) || goodText(p.about) ? 1 : 0); }
    /* a probed url that did not answer 200 sorts last, trusted or not (same as the build's sort_key) */
    function dead(p) { return p.probe && p.probe.http !== 200 ? 1 : 0; }
    /* «usefulness» = how many independent signals say the plugin is worth installing; only signals the catalog already has.
       A dead or risky plugin never scores. Months are counted from the newest of updated/pushed. */
    function nameKey(p) { return String(p.name || '').toLowerCase().replace(/[^a-zа-яё0-9]+/g, ''); }
    function ageMonths(p) { var d = p.updated || p.pushed; if (!d) return null; var t = Date.parse(d); return isNaN(t) ? null : (Date.now() - t) / 2592e6; }
    function score(p) {
        if (dead(p) || isRisk(p) || isBlocked(p.url)) return -1;
        var m = ageMonths(p), sc = Math.min(4, (p.sources || []).length) + Math.log(1 + (p.stars || 0)) / Math.LN2 * 1.5
            + (trustedOk(p) ? 3 : 0) + (described(p) ? 1 : 0) - riskRank(p) * 2 + (p.probe && p.probe.lampa ? 1 : 0);
        sc += m == null ? 0 : m <= 6 ? 2 : m <= 12 ? 1 : m > 24 ? -1 : 0;
        return sc;
    }
    var REC_MIN = 10, REC_MAX = 60;
    /* one best plugin per name (the rest are variants of it), best first */
    function recommended(list) {
        var best = {};
        list.forEach(function (p) { var k = nameKey(p); if (!k) return; var sc = score(p); if (sc < REC_MIN) return; if (!best[k] || sc > best[k].sc) best[k] = { p: p, sc: sc }; });
        return Object.keys(best).map(function (k) { return best[k]; }).sort(function (x, y) { return y.sc - x.sc; }).slice(0, REC_MAX).map(function (x) { return x.p; });
    }
    function byTrust(x, y) {
        return cmp(dead(x), dead(y)) || cmp(trustedOk(y) ? 1 : 0, trustedOk(x) ? 1 : 0) || cmp(riskRank(x), riskRank(y)) || cmp(described(y), described(x)) || cmp(y.stars || 0, x.stars || 0) ||
            cmp(y.updated || y.pushed || '', x.updated || x.pushed || '') ||
            cmp(x.owner_created || '9999', y.owner_created || '9999') || cmp(x.name.toLowerCase(), y.name.toLowerCase());
    }

    function catRows(all, ctx) {
        var g = {};
        all.forEach(function (p) { if (p.group !== GH_GROUP) (g[p.group || 'Разное'] = g[p.group || 'Разное'] || []).push(p); }); /* GH_GROUP — отдельный ряд в planRows */
        var names = Object.keys(g).sort(function (a, b) { return g[b].length - g[a].length; });
        return names.map(function (n) {
            var list = g[n].sort(byTrust);
            return { id: 'cat:' + n, cat: n, title: n, count: list.length, total: list.length, items: list, build: function (p) { return pluginCard(p, ctx); } };
        });
    }

    /* tag → regexp over name / description / topics / file name; no lookbehind (old TV browsers): a word starts after a non-letter */
    var TAGS = [
        ['Рейтинги и Кинопоиск', 'ratings?|рейтинг|imdb|kinopoisk|кинопоиск|letterboxd|metacritic|rotten'],
        ['Карточка фильма', 'cardify|карточк|трейлер|trailers?|актёр|актер|persons?|персон'],
        ['Темы и оформление', 'themes?|тем[аыу]|skins?|стил[иья]|оформлен|дизайн|glass|netflix|apple ?tv|шрифт|fonts?|анимац|animations?|логотип|logos?|постер|posters?'],
        ['Плеер', 'player|плеер|воспроизвед|playback|качеств|buffer|буфер|\\bhls|timecode|таймкод'],
        ['Субтитры', 'субтитр|subtitles?|\\bsubs\\b|\\bsrt\\b|opensubtitles'],
        ['Озвучка и звук', 'озвучк|аудио|audio|дорожк|dubb?|dolby|atmos|звук'],
        ['Пропуск заставки', 'skip|пропуск|заставк|intro|titles|титры'],
        ['TorrServer и торренты', 'torrserver|торрсервер|torrents?|торрент|jackett|jacred|prowlarr|rutor|kinozal|rutracker'],
        ['Lampac', 'lampac|лампак'],
        ['Парсеры и поиск', 'парсер|parser|поиск|\\bsearch'],
        ['Онлайн-балансеры', 'online|онлайн|balanser|балансер|rezka|filmix|kodik|collaps|alloha|videocdn|kinopub|vkvideo|stream(?:s|ing)?'],
        ['Закладки и история', 'закладк|избранн|bookmarks?|favorites?|favourites?|истори|history|продолж|resume|watch ?list|просмотрен'],
        ['Синхронизация и бэкап', 'синхрон|\\bsync|\\bcub\\b|backup|бэкап|резервн|trakt|simkl'],
        ['Пульт и управление', 'пульт|remote|клавиш|keyboard|hotkeys?|gamepad|геймпад|мыш[ьи]|mouse|жест|gestures?|навигац|управлен'],
        ['Каталоги и подборки', 'подборк|коллекц|collections?|каталог|catalog|категор|studios?|студи|жанр|genres?|новинк'],
        ['IPTV и ТВ', 'iptv|\\bepg\\b|телевид|телеканал|tv ?channels?|плейлист|playlist|m3u'],
        ['Радио и музыка', 'radio|радио|music|музык|spotify|deezer'],
        ['Аниме', 'anime|аниме|shikimori|шикимори|myanimelist|\\bmal\\b|yummyanime'],
        ['Прокси и обход блокировок', 'proxy|прокси|vpn|обход|блокиров|anti ?block'],
        ['Совместимость с ТВ', 'webos|tizen|android ?tv|smart ?tv|samsung|старых тв|производительн|оптимиз|performance'],
        ['Jellyfin, Plex, DLNA', 'jellyfin|\\bplex\\b|\\bemby\\b|medi[ao][ _-]?server|медиасервер|dlna|self-hosted'],
        ['Уведомления и сезоны', 'уведомл|notifications?|календар|calendar|ожидаем|новых серий|new episodes'],
        ['Статистика', 'статистик|statistics|\\bstats?\\b|аналитик'],
        ['Telegram и боты', 'telegram|телеграм|discord|\\bbot\\b']
    ];
    /* A plugin has one category (group) but any number of tags. A tag is set when its words are in the name, the file name, the
       topics or the alt names, or in the description's first 220 characters at least twice (one stray word in a long text is not enough).
       Tags with fewer than TAG_MIN plugins are not shown. */
    var TAG_MIN = 10, tagRx = null, tagMemo = {};
    function tagsOf(p) {
        if (!tagRx) tagRx = TAGS.map(function (t) { return [t[0], new RegExp('(?:^|[^a-zа-яё0-9])(?:' + t[1].replace(/\\b/g, '') + ')', 'i'), new RegExp('(?:^|[^a-zа-яё0-9])(?:' + t[1].replace(/\\b/g, '') + ')', 'gi')]; });
        var k = p.id || p.url;
        if (tagMemo[k]) return tagMemo[k];
        var strong = [p.name, (p.topics || []).join(' '), ((p.url || '').split('/').pop() || '').replace(/\.js.*$/, '').replace(/[_.-]/g, ' '), (p.alt_names || []).join(' ')].join(' ');
        var weak = (p.descr || p.adescr || '').slice(0, 220);
        return (tagMemo[k] = tagRx.filter(function (t) { t[2].lastIndex = 0; return t[1].test(strong) || (weak.match(t[2]) || []).length >= 2; }).map(function (t) { return t[0]; }));
    }
    function tagRows(all, ctx) {
        var g = {};
        all.forEach(function (p) { tagsOf(p).forEach(function (t) { (g[t] = g[t] || []).push(p); }); });
        return Object.keys(g).filter(function (n) { return g[n].length >= TAG_MIN; }).sort(function (a, b) { return g[b].length - g[a].length; }).map(function (n) {
            var list = g[n].sort(byTrust);
            return { id: 'tag:' + n, tag: true, title: n, count: list.length, total: list.length, items: list, build: function (p) { return pluginCard(p, ctx); } };
        });
    }

    function planRows(state) {
        var s = settings(), c = cache(), inst = installedMap(), nw = newIdsMap();
        /* installed plugins stay visible (in «Установленные») even when hidden here, so they can still be removed */
        var full = buildCatalog(), all = full.filter(function (p) { return !(s.hide_github && p.found) && !(s.hide_risk && isRisk(p)); });
        /* установлено через стандартный раздел «Расширения» (или CUB), а в каталоге хаба нет — всё равно показываем */
        var known = {}, seen = {};
        full.forEach(function (p) { known[p.id] = 1; known[keyOf(p.url)] = 1; (p.mirrors || []).forEach(function (u) { known[keyOf(u)] = 1; }); });
        Object.keys(inst).forEach(function (k) {
            var v = inst[k];
            if (known[k] || seen[v.url] || v === inst[keyOf(HUB_URL)]) return;   /* the hub itself, under whatever URL it runs from */
            seen[v.url] = 1;
            var a = (v.local && v.local.author) || (v.cub && v.cub.author) || '';
            full.push({ id: k, name: v.name || (v.url.split('/').pop() || v.url).replace(/\.js.*$/, ''), url: v.url, author: a === '@hub' ? '' : a,
                descr: 'Установлен через стандартный раздел «Расширения»; в каталоге хаба его нет.', group: 'Установленные', sources: ['Lampa'],
                domain: v.url.split('/')[2] || '' });
        });
        var ctx = { inst: inst, nw: nw, all: full, it: instDates() };
        var plug = function (p) { return pluginCard(p, ctx); };
        var when = c.ts ? new Date(c.ts).toISOString().slice(0, 10) : (SEED && SEED.generated) || '—';
        /* broken first (failed to load in Lampa, blocked, or the live check failed), then newest installed first */
        var broken = function (p) {
            var v = inst[p.id], st = statFresh(p.url);
            return loadFailed(p.url) || loadFailed(v.url) || isBlocked(p.url) || !!(st && st.ok === 0) ? 1 : 0;
        };
        /* enabled ones first, then broken first, then newest installed first */
        var instList = full.filter(function (p) { return inst[p.id]; }).sort(function (x, y) { return cmp(inst[y.id].status ? 1 : 0, inst[x.id].status ? 1 : 0) || cmp(broken(y), broken(x)) || (inst[y.id].ord || 0) - (inst[x.id].ord || 0); });
        var instOn = instList.filter(function (p) { return inst[p.id].status; }).length;
        /* plugins another plugin loads run here too: they close the list, with the «Подключён» badge */
        var conn = full.filter(function (p) { return !inst[p.id] && !isBlocked(p.url) && isLoaded(p); });
        instOn += conn.length; instList = instList.concat(conn);
        var fresh = all.filter(function (p) { return p.updated && !p.found; }).sort(function (x, y) { return x.updated < y.updated ? 1 : -1; }).slice(0, 40);
        var hist = history().slice(0, 60);
        var popular = all.filter(function (p) { return p.popular && !p.found; });
        /* всё найденное автопоиском — одним рядом; в своих категориях они тоже остаются (если не скрыты в настройках) */
        var ghFound = full.filter(function (p) { return p.found && !(s.hide_risk && isRisk(p)); }).sort(byTrust);
        var cats = catRows(all, ctx);

        var A = {
            search: { title: 'Поиск', n: String(all.length).replace(/\B(?=(\d{3})+(?!\d))/g, ' '), run: function () { page.search(all); } },
            reload: { id: 'reload', title: 'Перезагрузить', sub: reloadSub(), pending: pending().add + pending().rem > 0, run: function () { window.location.reload(); } },
            refresh: { id: 'refresh', title: 'Обновить каталог', sub: 'обновлён ' + when, run: function () { runRefresh(); } },
            add: { title: 'Добавить по адресу', run: function () { page.addByUrl(); } },
            sources: { title: 'Источники', run: function () { showSources(pageToggle); } },
            settings: { title: 'Настройки', run: function () { showSettings(function () { if (page) { page.rebuild(); } }); } }
        };
        var rows = [];
        if (state.q) {
            var q = state.q.toLowerCase();
            var at = q.charAt(0) === '@' ? q.slice(1) : q;
            var res = all.filter(function (p) {
                return [p.name, p.descr, p.adescr, p.about, p.group, p.author, p.url, (p.alt_names || []).join(' '), tagsOf(p).join(' ')].join(' ').toLowerCase().indexOf(q) >= 0;
            });
            /* relevance first, so «quality» finds the plugin called Quality before any text that merely mentions it: exact name,
               name starts with it, name contains it, author, then the rest; equals go by trust (byTrust), blocked ones last */
            var score = function (p) {
                var n = String(p.name || '').toLowerCase(), names = [n].concat((p.alt_names || []).map(function (a) { return String(a).toLowerCase(); }));
                var file = (String(p.url || '').split('/').pop() || '').replace(/\.js.*$/i, '').toLowerCase();
                if (names.indexOf(q) >= 0 || file === q) return 5;
                if (names.some(function (x) { return x.indexOf(q) === 0; })) return 4;
                if (names.some(function (x) { return x.indexOf(q) >= 0; }) || file.indexOf(q) >= 0) return 3;
                if (at && String(p.author || '').toLowerCase().replace(/^@/, '') === at) return 2;
                return 1;
            };
            res = res.map(function (p, i) { return { p: p, s: score(p) * 2 + (isBlocked(p.url) ? 0 : 1), i: i }; })
                .sort(function (x, y) { return y.s - x.s || byTrust(x.p, y.p) || x.i - y.i; })
                .map(function (x) { return x.p; });
            A.search.n = res.length + ' / ' + A.search.n;   /* found / total, on the right like the other counters */
            /* first card: a way back to the whole catalog (Back does the same) */
            rows.push({ id: 'search', title: 'Поиск: ' + state.q, count: res.length, total: res.length, empty: 'Ничего не найдено. Попробуйте другое слово или сбросьте поиск.', items: [{ reset: true }].concat(res), build: function (p) {
                return p.reset ? tileCard({ title: 'Сбросить поиск', sub: '«' + state.q + '» · показать весь каталог', run: function () { page.clearSearch(); } }) : plug(p);
            } });
        }
        rows.push({ id: 'inst', title: 'Установленные', count: instList.length, total: instList.length, nlabel: instOn + ' / ' + instList.length, items: instList, build: plug,
            empty: 'Здесь пока пусто. Выберите категорию слева, откройте плагин и нажмите «Установить».' });
        if (fresh.length) rows.push({ id: 'fresh', title: 'Новое и обновлённое', count: fresh.length, total: fresh.length, items: fresh, build: plug });
        if (hist.length) rows.push({ id: 'hist', title: 'История', count: history().length, total: hist.length, items: hist, build: function (e) { return historyCard(e, ctx); } });
        var rec = recommended(all.filter(function (p) { return !p.found; }));   /* installed ones stay (with their badge): a card must not vanish from under the cursor right after «Установить» */
        if (rec.length) rows.push({ id: 'rec', title: 'Рекомендуем', count: rec.length, total: rec.length, items: rec, build: plug });
        if (popular.length) rows.push({ id: 'popular', title: 'Популярные', count: popular.length, total: popular.length, items: popular, build: plug });
        if (ghFound.length) rows.push({ id: 'github', title: GH_GROUP, count: ghFound.length, total: ghFound.length, items: ghFound, build: plug });
        cats.forEach(function (r) { rows.push(r); });
        tagRows(all, ctx).forEach(function (r) { rows.push(r); });
        var out = rows.filter(function (r) { return r.items.length || r.id === 'inst' || r.id === 'search'; });
        out.top = [A.search, A.reload, A.refresh]; out.bottom = [A.add, A.sources, A.settings]; out.total = all.length;
        return out;
    }

    /* page: a category menu on the left (like Lampa's own menu), a vertically scrolling grid of the category's cards on the right.
       Moving over the menu previews the category; OK or → goes into the grid, ← at the grid's left edge or Back returns to the menu. */
    function openPage() {
        if (page) return;
        injectCss(); dirty();
        var prev = Lampa.Controller.enabled().name;
        var P = page = { defs: [], menuNodes: {}, menuLast: null, on: null, zone: 'menu', state: { q: '' } };
        var G = P.grid = { els: [], shown: 0, active: 0, last: null, def: null, lead: 0 };
        var memo = {}; /* last card per category: coming back restores the scroll and the focus */
        P.html = $('<div class="extensions hub-page"><div class="hub-wrap"><div class="hub-side"><div class="hub-side__head"><div class="hub-side__title">Хаб расширений</div><div class="hub-side__sub"></div></div>' +
            '<div class="hub-side__body"></div></div><div class="hub-main"><div class="hub-main__head"><div class="hub-main__title"></div><div class="hub-main__pos"></div></div><div class="hub-main__body"></div></div></div></div>');
        var back = Lampa.Template.get('head_backward', { title: '' });
        back.find('.head-backward__button').on('click', function () { Lampa.Controller.back(); });
        P.html.find('.hub-side__head').prepend(back[0]);
        P.side = new Lampa.Scroll({ mask: true, over: true });
        P.gs = new Lampa.Scroll({ mask: true, over: true, step: 260 });
        P.html.find('.hub-side__body').append(P.side.render());
        P.html.find('.hub-main__body').append(P.gs.render());
        var gridEl = el('div', 'hub-grid'), sentinel = el('div', 'hub-sentinel');
        P.gs.body(true).appendChild(gridEl); P.gs.body(true).appendChild(sentinel);
        var titleEl = P.html.find('.hub-main__title'), posEl = P.html.find('.hub-main__pos'), subEl = P.html.find('.hub-side__sub');
        var vis = function () { try { Lampa.Layer.visible(P.gs.render(true)); } catch (e) { /* ignore */ } };

        P.side.onWheel = function (step) { if (P.zone !== 'menu') P.toMenu(); Lampa.Controller.enabled().controller[step > 0 ? 'down' : 'up'](); };
        P.gs.onWheel = function (step) { if (P.zone !== 'grid') P.toGrid(); Lampa.Controller.enabled().controller[step > 0 ? 'down' : 'up'](); };

        /* «12 / 1635»: the focused card's place in the category (leading service tiles, e.g. «Сбросить поиск», do not count) */
        G.pos = function (k) {
            var total = G.def ? G.def.total : 0;
            posEl.empty();
            if (!total) return;
            if (k >= G.lead) posEl.append($('<b></b>').text(k - G.lead + 1)).append(document.createTextNode(' / ' + total));
            else posEl.text(total);
        };
        /* cards per row; reading offsetTop forces a layout, so it is counted once per category (when a full row exists) */
        G.cols = function () {
            if (G.colsN) return G.colsN;
            var f = G.els[0], n = 0;
            if (!f) return 1;
            for (var i = 0; i < G.els.length && G.els[i].offsetTop === f.offsetTop; i++) n++;
            if (n && n < G.els.length) G.colsN = n;
            return n || 1;
        };
        /* Layer.visible walks every card of the grid: while ↑/↓ is held it runs once the focus stops, not on every step
           (images and status lines of the cards flown past are not needed) */
        var visT = 0;
        function visSoon() { clearTimeout(visT); visT = setTimeout(function () { if (page === P) vis(); }, 180); }
        G.more = function (n) {
            var items = G.def ? G.def.items : [], end = Math.min(items.length, G.shown + (n || 24));
            for (; G.shown < end; G.shown++) {
                (function (item, k) {
                    var node = G.def.build(item);
                    node.addEventListener('hover:focus', function () {
                        G.last = node; G.active = k; G.pos(k); if (G.def && G.def.id !== 'search') memo[G.def.id] = k;
                        var now = Date.now(), quick = now - P.touched < 300;
                        P.touched = now;
                        /* Lampa scrolls with a 0.3 s transform transition that every key repeat restarts from its slow start, so
                           a held ↑/↓ crawls behind the focus and stutters: quick repeats jump at once, a lone press stays smooth */
                        if (quick) P.gs.immediate(node, true); else P.gs.update(node, true);
                        /* the user outran the background fill: one more row right now, the rest in the background */
                        if (k >= G.shown - G.cols() && G.shown < items.length) G.more(G.cols());
                        G.ahead();
                        visSoon();
                    });
                    gridEl.appendChild(node);
                    G.els.push(node);
                    if (Lampa.Controller.own(G)) Lampa.Controller.collectionAppend($(node));
                })(items[G.shown], G.shown);
            }
            visSoon();
        };
        /* Cards ahead of the focus are built in the background, one row per tick, so a key press never waits for a batch:
           building 24 cards inside the focus handler stopped the scroll on a TV box for a good part of a second */
        var aheadT = 0, AHEAD_ROWS = 6;
        G.ahead = function () {
            if (aheadT) return;
            aheadT = setTimeout(function step() {
                aheadT = 0;
                if (page !== P || !G.def) return;
                var c = G.cols(), need = Math.min(G.def.items.length, G.active + 1 + c * AHEAD_ROWS);
                if (G.shown >= need) return;
                G.more(c);
                aheadT = setTimeout(step, 16);
            }, 16);
        };
        /* The grid's cards are equal and in reading order, so the neighbour is plain index arithmetic. Navigator.move reads
           getBoundingClientRect of EVERY card on each key press (a forced layout over the whole grid: hundreds of ms on a TV
           box with a few hundred cards) - this is what made holding ↑/↓ stutter. */
        G.step = function (dir) {
            var items = G.def ? G.def.items : [], c = G.cols(), k = G.active, t;
            if (!G.els.length) return;
            if (dir === 'up') t = k - c;
            else if (dir === 'left') t = k - 1;
            else {
                t = dir === 'down' ? k + c : k + 1;
                if (t >= G.els.length && G.shown < items.length) G.more(Math.max(c, t - G.els.length + 1));
                /* below a short last row: the last card, as the spatial search does */
                if (dir === 'down' && t >= G.els.length && Math.floor(k / c) < Math.floor((G.els.length - 1) / c)) t = G.els.length - 1;
            }
            if (t < 0 || t >= G.els.length || t === k) return;
            Lampa.Controller.collectionFocus(G.els[t], P.gs.render(true));
        };
        G.focusAt = function (k) {
            var n = G.def ? G.def.items.length : 0;
            if (!n) return;
            k = Math.max(0, Math.min(k, n - 1));
            while (G.shown <= k && G.shown < n) G.more();
            G.last = G.els[k] || null; G.active = k;
        };
        /* touch / mouse scrolling does not move focus: the end of the grid asks for the next batch itself */
        var io = null;
        try {
            io = new IntersectionObserver(function (e) { if (e[0] && e[0].isIntersecting && G.def && G.shown < G.def.items.length) G.more(); }, { rootMargin: '600px' });
            io.observe(sentinel);
        } catch (e) { io = null; }

        /* show a category's cards in the grid */
        P.show = function (def, idx) {
            G.def = def; G.els = []; G.shown = 0; G.active = 0; G.last = null; G.colsN = 0; G.lead = def.items.length - def.total;
            if (idx == null) idx = def.id !== 'search' && memo[def.id] || 0;
            gridEl.innerHTML = ''; cards = {};
            titleEl.text(def.title);
            if (!def.items.length) gridEl.appendChild(el('div', 'hub-empty', def.empty || 'Пусто'));
            /* enough to fill the screen; the rest follows in the background (G.ahead) */
            G.more(18);
            try { P.gs.reset(); } catch (e) { /* ignore */ }
            if (idx) G.focusAt(idx);
            G.pos(idx ? G.active : -1);
            if (idx) { var n = G.els[G.active]; if (n) { try { P.gs.update(n, true); } catch (e) { /* ignore */ } } }
            clearTimeout(visT); vis();
            G.ahead();
        };
        var showT = 0;
        /* the menu item under the cursor selects its category; walking down the menu previews each one after a short pause */
        P.select = function (def, now) {
            if (P.on) P.on.className = P.on.className.replace(' hub-mi--on', '');
            var n = P.menuNodes[def.id];
            if (n) { n.className += ' hub-mi--on'; P.on = n; }
            clearTimeout(showT);
            if (G.def === def) return;
            if (now) P.show(def); else showT = setTimeout(function () { if (page === P) P.show(def); }, 140);
        };

        P.clear = function () {
            var b = P.side.body(true);
            while (b.firstChild) b.removeChild(b.firstChild);
            P.menuNodes = {}; P.on = null; P.menuLast = null; reloadNode = null; progNode = null;
        };
        function fmt(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ' '); }
        function menuFocus(node) { node.addEventListener('hover:focus', function () { P.touched = Date.now(); P.menuLast = node; P.zone = 'menu'; P.side.update(node, true); }); return node; }
        function catItem(def) {
            var n = el('div', 'hub-mi selector layer--visible layer--render');
            n.appendChild(el('div', 'hub-mi__t', def.title));
            n.appendChild(el('div', 'hub-mi__n', def.nlabel || fmt(def.total)));   /* «Установленные»: active / installed */
            menuFocus(n);
            n.addEventListener('hover:focus', function () { P.select(def); });
            n.addEventListener('hover:enter', function () { P.select(def, true); P.toGrid(); });
            P.menuNodes[def.id] = n;
            return n;
        }
        /* after an install / enable / disable: update what changed in place (badges, counters, rows not on screen) without
           redrawing the grid the user is looking at; a redraw makes the list flash and can move the focus */
        P.sync = function () {
            var plan = planRows(P.state);
            plan.forEach(function (d) {
                var old = (P.defs || []).filter(function (x) { return x.id === d.id; })[0];
                if (!old) return;
                old.count = d.count; old.total = d.total; old.nlabel = d.nlabel; old.build = d.build;
                if (G.def !== old) old.items = d.items;
                var n = P.menuNodes[d.id];
                if (n && n.childNodes[1]) n.childNodes[1].textContent = d.nlabel || fmt(d.total);
            });
            refreshCards(); syncReload();
        };
        /* the row the user is on needs a redraw only when its content changes (the installed list); otherwise sync */
        P.after = function (removed) { if (removed || (G.def && G.def.id === 'inst')) P.rebuild(true); else P.sync(); };
        P.fill = function (keepId, keepIdx) {
            P.clear();
            var plan = P.defs = planRows(P.state), body = P.side.body(true), def = null;
            subEl.text('v' + HUB_VERSION + ' · ' + fmt(plan.total) + ' без дублей');
            plan.top.forEach(function (a) { body.appendChild(menuFocus(actionCard(a))); });
            body.appendChild(el('div', 'hub-sep'));
            var tagSep = false;
            plan.forEach(function (d) {
                if (d.tag && !tagSep) { tagSep = true; body.appendChild(el('div', 'hub-sep')); body.appendChild(el('div', 'hub-side__cap', 'Теги')); }
                body.appendChild(catItem(d)); if (d.id === keepId) def = d;
            });
            body.appendChild(el('div', 'hub-sep'));
            plan.bottom.forEach(function (a) { body.appendChild(menuFocus(actionCard(a))); });
            if (!def) def = plan.filter(function (d) { return d.id === 'search' || (d.id === 'inst' && d.items.length); })[0] || plan.filter(function (d) { return d.items.length; })[0] || plan[0];
            G.def = null;
            P.select(def, true);
            P.menuLast = P.menuNodes[def.id];
            if (keepIdx && def.id === keepId) { P.show(def, keepIdx); }
            try { Lampa.Layer.update(P.html); } catch (e) { /* ignore */ }
        };
        /* soft: background refresh — redraw, but take focus only if the hub page has it (not an open card/menu) */
        /* a background redraw (catalog refresh finished) waits until the user has not pressed a key for a while:
           redrawing the whole page mid-scroll froze it for seconds on a TV box */
        var rebT = 0, REB_IDLE = 2500;
        P.rebuild = function (soft, whenIdle) {
            clearTimeout(rebT);
            var idle = Date.now() - (P.touched || 0);
            if (whenIdle && idle < REB_IDLE) { rebT = setTimeout(function () { if (page === P) P.rebuild(true, true); }, REB_IDLE - idle + 50); return; }
            var id = G.def && G.def.id, idx = G.active;
            P.fill(id, idx);
            var en = soft && Lampa.Controller.enabled && Lampa.Controller.enabled();
            if (!soft || (en && /^lampa_hub/.test(en.name || ''))) P.toggle();
        };

        Lampa.Controller.add('lampa_hub', {
            link: P,
            toggle: function () {
                P.zone = 'menu';
                Lampa.Controller.collectionSet(P.side.render(true));
                Lampa.Controller.collectionFocus(P.menuLast || false, P.side.render(true));
            },
            update: function () { },
            up: function () { Navigator.move('up'); },
            down: function () { Navigator.move('down'); },
            right: function () { P.toGrid(); },
            left: function () { },
            /* Back: an active search is cleared first, then out */
            back: function () { if (P.state.q) P.clearSearch(); else P.close(); }
        });
        Lampa.Controller.add('lampa_hub_line', {
            link: G,
            toggle: function () {
                P.zone = 'grid';
                Lampa.Controller.collectionSet(P.gs.render(true));
                Lampa.Controller.collectionFocus(G.last || G.els[0] || false, P.gs.render(true));
            },
            update: function () { },
            right: function () { G.step('right'); },
            left: function () { if (G.active % G.cols() === 0) P.toMenu(); else G.step('left'); },
            down: function () { G.step('down'); },
            up: function () { G.step('up'); },
            back: function () { P.toMenu(); }
        });
        P.toMenu = function () { P.zone = 'menu'; Lampa.Controller.toggle('lampa_hub'); };
        P.toGrid = function () {
            if (!G.els.length) return;
            P.zone = 'grid'; Lampa.Controller.toggle('lampa_hub_line');
        };
        /* back to where the user was: the grid card or the menu item */
        P.toggle = function () { if (P.zone === 'grid' && G.els.length) P.toGrid(); else P.toMenu(); };
        P.clearSearch = function () { P.state.q = ''; P.fill(null, 0); P.toMenu(); };
        P.search = function () {
            Lampa.Input.edit({ title: 'Поиск плагина', value: P.state.q || '', free: true, nosave: true }, function (v) {
                P.state.q = (v || '').trim();
                P.fill(P.state.q ? 'search' : null, 0);
                if (!P.state.q) return P.toMenu();
                /* focus the first hit, not the «Сбросить поиск» tile before it */
                if (G.def && G.def.id === 'search' && G.def.items.length > 1) { G.focusAt(1); P.toGrid(); } else P.toMenu();
            });
        };
        P.addByUrl = function () {
            Lampa.Input.edit({ title: 'Адрес плагина (https://…/plugin.js)', value: '', free: true, nosave: true }, function (v) {
                v = (v || '').trim();
                if (validUrl(v)) install({ id: keyOf(v), name: v.replace(/^https?:\/\//, '').split('/').slice(-1)[0] || v, url: v, sources: ['manual'] }, function () { P.rebuild(); });
                else { if (v) noty('Некорректный адрес'); P.toggle(); }
            });
        };
        P.close = function () {
            /* the hub reopens on the same category and card (a search result is not kept) */
            lastPos = G.def && G.def.id !== 'search' ? { id: G.def.id, idx: G.active } : null;
            clearTimeout(showT); clearTimeout(visT); clearTimeout(aheadT); clearTimeout(rebT); aheadT = 0;
            try { if (io) io.disconnect(); } catch (e) { /* ignore */ }
            try { P.side.destroy(); P.gs.destroy(); } catch (e) { /* ignore */ }
            P.html.remove();
            page = null; reloadNode = null; progNode = null; cards = {};
            $('body').removeClass('ambience--enable');
            Lampa.Controller.toggle(prev);
        };

        P.fill(lastPos ? lastPos.id : null, lastPos ? lastPos.idx : 0);
        $('body').addClass('ambience--enable').append(P.html);
        /* без этого у скролла нет высоты */
        try { Lampa.Layer.update(P.html); } catch (e) { /* ignore */ }
        if (lastPos && lastPos.idx && G.def && G.def.id === lastPos.id && G.els.length) { P.zone = 'grid'; }
        P.toggle();
        try { Lampa.Account.Api.plugins(function () { if (page === P) { dirty(); refreshCards(); } }); } catch (e) { /* not logged in */ }
    }

    function showMain() {
        if (seedState === 2) return openPage();
        /* the catalog may take a while: if the user has moved on meanwhile (player, another screen), don't pop up over it */
        var was = ctlName();
        withSeed(function () { if (ctlName() === was && !page) openPage(); });
    }
    function ctlName() { try { return Lampa.Controller.enabled().name; } catch (e) { return ''; } }

    /* ---- карточка плагина: блоки-«селекторы», чтобы пультом можно было прокрутить длинное содержимое ---- */
    var SCAN_SHORT = { ok: '✓ Код проверен', warn: '! Есть замечания', risk: '✕ Подозрительно' };
    var FAV = 'https://www.google.com/s2/favicons?sz=32&domain=';
    var SCAN_TXT = {
        miner: 'похоже на майнер', stealer: 'читает данные аккаунта/пароли и обращается к чужим адресам', eval: 'eval / динамически исполняемый код',
        obf: 'обфусцированный код — прочитать нельзя', cookie: 'работает с cookie', beacon: 'отправляет данные через sendBeacon', write: 'document.write',
        ipurl: 'обращается к серверам по IP-адресу', loader: 'подгружает другие скрипты', http: 'ставится по http — без шифрования',
        tracker: 'счётчики/аналитика (Google Analytics, Яндекс.Метрика…)', proxy: 'ходит через публичный CORS-прокси'
    };
    var SCAN_HEAD = { ok: ['✓ Проверка кода: замечаний нет', 'ok'], warn: ['! Проверка кода: есть замечания', 'warn'], risk: ['✕ Проверка кода: подозрительно', 'risk'],
        info: ['✓ Проверка кода: замечаний нет, есть заметки к сведению', 'ok'] };
    /* lazy: a list to put [img, src] into instead of loading now (cards load it when visible) */
    function fav(host, lazy) {
        var i = el('img', 'hub-fav'), u = FAV + encodeURIComponent(host); i.onerror = function () { i.style.display = 'none'; };
        if (lazy) lazy.push([i, u]); else i.src = u;
        return i;
    }
    function kv(k, v) { if (v == null || v === '') return null; var d = el('div', 'hub-rd__l'); d.appendChild(el('span', 'hub-rd__k', k + ': ')); d.appendChild(document.createTextNode(v + '')); return d; }
    function block(title, rows) {
        rows = rows.filter(Boolean);
        if (!rows.length) return null;
        /* a multi-line text (textNode) is one selector per paragraph / item, so a TV remote can scroll through a text taller
           than the window; the other rows of such a block then get a selector each (no selector nested in another) */
        var rowsSel = rows.some(function (r) { return typeof r !== 'string' && r.querySelector && r.querySelector('.selector'); });
        var d = el('div', 'hub-rd' + (rowsSel ? ' hub-rd--rows' : ' selector'));
        if (title) d.appendChild(el('div', 'hub-rd__t', title));
        rows.forEach(function (r) {
            var n = typeof r === 'string' ? el('div', 'hub-rd__l', r) : r;
            if (rowsSel && !n.querySelector('.selector') && !/(^| )selector( |$)/.test(n.className)) n.className += ' selector';
            d.appendChild(n);
        });
        return d;
    }
    function ageOf(d) {
        if (!d) return '';
        var y = (Date.now() - new Date(d).getTime()) / 31557600000;
        return d + (y >= 1 ? ' (' + Math.floor(y) + ' л.)' : ' (< года)');
    }
    function seedEntry(id) {
        var a = SEED && SEED.plugins || [];
        for (var i = 0; i < a.length; i++) if (a[i].id === id) return a[i];
        return null;
    }
    /* says what exactly was checked and when: the script at p.url as the build downloaded it, and whether this device has seen other code since */
    function scanBlock(p) {
        var sc = p.scan, se = seedEntry(p.id), pr = (se && se.probe) || p.probe || {};
        if (!sc) {
            var why = (p.sources || []).indexOf('Lampa') >= 0 ? 'плагина нет в каталоге хаба (установлен через стандартный раздел), сборка его не скачивала.'
                : !se ? 'плагин появился после сборки каталога (найден на устройстве), сборка его ещё не скачивала.'
                : 'сборка не смогла скачать скрипт' + (pr.http ? ' (HTTP ' + pr.http + ')' : '') + (pr.checked ? ', ' + pr.checked : '') + '.';
            return block('Проверка кода', ['Не проверялся: ' + why]);
        }
        /* v='ok' can still carry info-level codes (e.g. proxy): say they are notes, not «no findings» */
        var h = (sc.v === 'ok' || !SCAN_HEAD[sc.v]) && (sc.f || []).length ? SCAN_HEAD.info : SCAN_HEAD[sc.v] || SCAN_HEAD.ok, rows = [], sig = p.sig || (se && se.sig), seen = sigAll()[p.id];
        var t = el('div', 'hub-rd__l hub-flag--' + h[1], h[0]); rows.push(t);
        (sc.f || []).forEach(function (c) { rows.push('• ' + (SCAN_TXT[c] || c)); });
        if (sc.h && sc.h.length) rows.push(kv('Внешние адреса в коде' + (sc.n > sc.h.length ? ' (' + sc.n + ', первые ' + sc.h.length + ')' : ''), sc.h.join(', ')));
        rows.push(kv('Проверен скрипт', p.url + ' — скачан сборкой ' + (pr.checked || (SEED && SEED.generated) || '?')));
        if (sig && sig.h) rows.push(kv('Проверенная версия', 'хеш ' + sig.h + (sig.c ? ', коммит ' + (sig.c + '').slice(0, 7) : '')));
        if (sig && sig.h && seen && seen.h) {
            rows.push(seen.h === sig.h ? kv('На этом устройстве', 'тот же код (' + new Date(seen.t).toISOString().slice(0, 10) + ')')
                : el('div', 'hub-rd__l hub-flag--warn', '! Код по этому адресу изменился после проверки: сейчас хеш ' + seen.h + ' (' +
                    new Date(seen.t).toISOString().slice(0, 10) + '). Проверка относится к прежней версии.'));
        }
        rows.push(el('div', 'hub-rd__l hub-rd__note', 'Автоматический поиск подозрительных приёмов при сборке каталога. Это не гарантия безопасности — только то, что нашлось по шаблонам.'));
        return block('Проверка кода', rows);
    }
    function githubBlock(p) {
        if (!p.repo) return null;
        var own = p.repo.split('/')[0];
        return block('GitHub', [kv('Репозиторий', p.repo), kv('Звёзды', p.stars != null ? '★ ' + p.stars : ''), kv('Форки', p.forks), kv('Лицензия', p.license),
            p.archived ? el('div', 'hub-rd__l hub-flag--warn', '! Репозиторий в архиве — не поддерживается') : null,
            issuesRow(p), kv('Автор', own + (p.owner_type ? ' (' + (p.owner_type === 'Organization' ? 'организация' : 'пользователь') + ')' : '')),
            kv('Подписчиков у автора', p.owner_followers), kv('Репозиториев у автора', p.owner_repos), kv('Аккаунт создан', ageOf(p.owner_created)),
            kv('Репозиторий создан', ageOf(p.created)), kv('Последний коммит', p.pushed), kv('Ссылка', p.homepage)]);
    }

    /* extra detail rows, all computed on the device from catalog fields (no extra requests except «Что нового») */
    function daysSince(d) { var t = d && new Date(d).getTime(); return t ? Math.max(0, Math.floor((Date.now() - t) / 864e5)) : null; }
    function freshRow(p) {
        var d = p.pushed || p.updated || (p.probe || {}).updated, n = daysSince(d);
        if (n == null) return null;
        var when = n < 1 ? 'сегодня' : n + ' дн. назад', cls = n <= 180 ? 'ok' : n <= 730 ? 'warn' : 'risk',
            lab = n <= 180 ? '✔ Живой проект' : n <= 730 ? 'Давно не обновлялся' : '! Похоже, заброшен';
        return el('div', 'hub-rd__l hub-flag--' + cls, lab + ': обновлялся ' + when + ' (' + d + ')');
    }
    function issuesRow(p) {
        if (p.issues == null || !p.stars && !p.created) return null;
        var yrs = Math.max(1, (Date.now() - new Date(p.created || Date.now()).getTime()) / 31557600000), per = p.stars ? Math.round(p.issues * 100 / p.stars) : null;
        var t = p.issues + ' откр. issues' + (p.stars ? ' на ' + p.stars + ' ★ (' + per + ' на 100 ★)' : '') + (p.created ? ', репозиторию ' + (yrs < 1.5 ? 'около года' : Math.floor(yrs) + ' л.') : '');
        return el('div', 'hub-rd__l' + (p.issues >= 10 && p.stars != null && p.issues * 2 > p.stars ? ' hub-flag--warn' : ''), 'Issues: ' + t);
    }
    function compatRow(p) {
        var txt = [p.topics && p.topics.join(' '), p.descr, p.about].join(' '), out = [];
        if (/webos|lg ?tv/i.test(txt)) out.push('webOS (LG)');
        if (/tizen|samsung/i.test(txt)) out.push('Tizen (Samsung)');
        if (/android ?tv|androidtv|apple ?tv|tvos|google ?tv|\bandroid\b/i.test(txt)) out.push('Android / TV-приставки');
        if (/\bios\b|iphone/i.test(txt)) out.push('iOS');
        return out.length ? kv('Платформы (по описанию)', out.join(', ')) : null;
    }
    function samePlugin(x, ref) { return x.id === ref || x.url === ref || (x.mirrors || []).indexOf(ref) >= 0; }
    /* a row that opens another plugin's window */
    function linkRow(label, x, back) {
        var r = el('div', 'hub-rd__l selector'); r.appendChild(el('span', 'hub-rd__k', label === '•' ? '• ' : label + ': ')); r.appendChild(document.createTextNode(x.name + (x.dup ? ' (' + String(x.url).split('/').pop() + ')' : '') + (x.stars != null ? ' · ★ ' + x.stars : '')));
        $(r).on('hover:enter', function () { Lampa.Modal.close(); setTimeout(function () { showDetail(x, back); }, 30); });
        return r;
    }
    function relatedRows(p, back) {
        var all = buildCatalog(), rows = [], seen = {}, a = (p.author || '').toLowerCase();
        seen[p.id] = 1;
        (p.descr_from ? all.filter(function (x) { return x.id === p.descr_from; }) : []).concat((p.mirrors || []).map(function (m) { return all.filter(function (x) { return x.id !== p.id && samePlugin(x, m); })[0]; }))
            .forEach(function (x) { if (x && !seen[x.id]) { seen[x.id] = 1; rows.push(linkRow(x.id === p.descr_from ? 'Оригинал' : 'Копия / зеркало', x, back)); } });
        var nk = nameKey(p), vars = nk ? all.filter(function (x) { return !seen[x.id] && nameKey(x) === nk; }).sort(function (x, y) { return score(y) - score(x); }) : [];
        if (vars.length) {
            rows.push(el('div', 'hub-rd__l', 'Другие варианты с таким названием (' + vars.length + '):'));
            vars.slice(0, 6).forEach(function (x) { seen[x.id] = 1; x.dup = true; rows.push(linkRow('•', x, back)); });
            if (vars.length > 6) rows.push(el('div', 'hub-rd__l hub-rd__note', 'и ещё ' + (vars.length - 6)));
        }
        if (a) {
            var mine = all.filter(function (x) { return x.author && x.author.toLowerCase() === a && !seen[x.id]; })
                .sort(function (x, y) { return (y.stars || 0) - (x.stars || 0); });
            if (mine.length) {
                var cnt = {}; mine.forEach(function (x) { cnt[x.name] = (cnt[x.name] || 0) + 1; });
                mine.forEach(function (x) { x.dup = cnt[x.name] > 1; });
                rows.push(el('div', 'hub-rd__l', 'Другие плагины автора (' + mine.length + '):'));
                mine.slice(0, 8).forEach(function (x) { rows.push(linkRow('•', x, back)); });
                if (mine.length > 8) rows.push(el('div', 'hub-rd__l hub-rd__note', 'и ещё ' + (mine.length - 8)));
            }
        }
        return rows;
    }
    /* «Что нового»: last commits from GitHub (one request, unauthenticated, cached for the session; a rate limit just hides the block) */
    var NEWS = {};
    function loadNews(p, done) {
        if (!p.repo) return done(null);
        if (NEWS[p.repo] !== undefined) return done(NEWS[p.repo]);
        httpJSON('https://api.github.com/repos/' + p.repo + '/commits?per_page=5', { nofallback: true, timeout: 8000 }, function (j) {
            NEWS[p.repo] = (j instanceof Array ? j : []).map(function (c) {
                var m = c && c.commit || {};
                return ((m.author && m.author.date || '').slice(0, 10)) + ' — ' + String(m.message || '').split('\n')[0].slice(0, 120);
            }).filter(function (x) { return x.length > 14; });
            done(NEWS[p.repo]);
        }, function () { NEWS[p.repo] = null; done(null); });
    }

    /* README: разбор Markdown в DOM только через createElement/textContent — без HTML, ссылок, картинок и скриптов */
    /* plain: a plain-text field (header comment), where '<id>' is text, not an HTML tag to drop */
    /* plain: only `code` and **bold** are markup; '*.js', '__init__' and '<id>' stay as written, a [link](url) keeps its url */
    function mdInline(t, plain) {
        var f = document.createDocumentFragment(), last = 0, m,
            re = plain ? /(\*\*[^*\s][^*]*\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\))/g : /(\*\*[^*]+\*\*|__[^_]+__|`[^`]+`|\*[^*\s][^*]*\*|\[[^\]]+\]\([^)]*\)|<[^>]+>)/g;
        if (!plain) t = t.replace(/!\[[^\]]*\]\([^)]*\)/g, '');
        t = t.replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>');
        while ((m = re.exec(t))) {
            if (m.index > last) f.appendChild(document.createTextNode(t.slice(last, m.index)));
            var x = m[0];
            if (x.charAt(0) === '<') { if (plain) f.appendChild(document.createTextNode(x)); /* иначе HTML-теги выкидываем */ }
            else if (x.charAt(0) === '`') f.appendChild(el('code', '', x.slice(1, -1)));
            else if (x.charAt(0) === '[') {
                f.appendChild(el('span', 'hub-md__a', x.slice(1, x.indexOf(']('))));
                if (plain) f.appendChild(document.createTextNode(' (' + x.slice(x.indexOf('](') + 2, -1) + ')'));
            }
            else if (x.slice(0, 2) === '**' || x.slice(0, 2) === '__') f.appendChild(el('strong', '', x.slice(2, -2)));
            else f.appendChild(el('em', '', x.slice(1, -1)));
            last = m.index + x.length;
        }
        if (last < t.length) f.appendChild(document.createTextNode(t.slice(last)));
        return f;
    }
    /* plain: a plain-text field (header comment, auto / lampaguide description), not Markdown: its single line breaks are
       kept (a wrapped line, starting lowercase or after ',', joins the previous one; an indented one continues a list item),
       a short 'Label:' line is a heading and '=====' rules are dropped */
    function mdBlocks(md, plain) {
        md = (md + '').replace(/\r/g, '');
        if (!plain) md = md.replace(/<!--[\s\S]*?-->/g, '').replace(/<(script|style)[\s\S]*?<\/\1>/gi, '');  /* plain text is text: kept */
        var out = [], para = [], code = null, ctx = null;   /* ctx (plain): the previous line was 'p' text or an 'li' item */
        var ind0 = [];  /* plain: indents of the open list levels; a list's first item is level 0 however far it is indented */
        function flush() { if (para.length) { var t = para.join(plain ? '\n' : ' ').trim(); if (t) out.push({ k: 'p', t: t }); para = []; } }
        md.split('\n').forEach(function (ln) {
            var was = ctx; ctx = null;
            if (/^\s*(```|~~~)/.test(ln)) { if (code) { out.push({ k: 'code', t: code.join('\n') }); code = null; } else { flush(); code = []; } return; }
            if (code) { code.push(ln); return; }
            var h = ln.match(/^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/);
            if (h) { flush(); if (h[2].trim()) out.push({ k: 'h', l: Math.min(h[1].length, 3), t: h[2].trim() }); return; }
            var li = ln.match(/^(\s*)([-*+\u2022]|\d+[.)])\s+(.*)$/);
            if (li) {
                var ind = li[1].replace(/\t/g, '    ').length, dep = Math.floor(ind / 2);
                if (plain) {
                    if (was !== 'li') ind0 = [];  /* a heading, paragraph or blank line ended the previous list */
                    while (ind0.length && ind0[ind0.length - 1] > ind) ind0.pop();
                    if (!ind0.length || ind0[ind0.length - 1] < ind) ind0.push(ind);
                    dep = ind0.length - 1;
                }
                flush(); out.push({ k: 'li', d: Math.min(dep, 3), n: /\d/.test(li[2]) ? li[2] : '•', t: li[3] });
                ctx = 'li'; return;
            }
            if (/^\s*>/.test(ln)) { flush(); out.push({ k: 'q', t: ln.replace(/^\s*>\s?/, '') }); return; }
            if (/^\s*\|?[\s:-]+\|[\s|:-]*$/.test(ln)) return;
            if (/^\s*\|.*\|\s*$/.test(ln)) { flush(); out.push({ k: 'row', t: ln.replace(/^\s*\||\|\s*$/g, '').split('|').map(function (c) { return c.trim(); }).join('  ·  ') }); return; }
            if (!ln.trim() || /^\s*(?:[-*_]\s*){3,}$/.test(ln) || (plain && /^\s*(?:[=~#*_-]\s*){3,}$/.test(ln))) { flush(); return; }
            var t = ln.trim();
            if (plain) {
                var last = was === 'li' ? out[out.length - 1] : null, prev = last ? last.t : para[para.length - 1] || '';
                var wrap = /^[a-z\u0430-\u044f\u0451(]/.test(t) || /[,(\-\u2013\u2014]$/.test(prev);
                if (last && (wrap || /^\s/.test(ln))) { last.t += ' ' + t; ctx = 'li'; return; }
                if (was === 'p' && wrap) { para[para.length - 1] += ' ' + t; ctx = 'p'; return; }
                if (t.length <= 40 && /^[^:]+:$/.test(t)) { flush(); out.push({ k: 'h', l: 3, t: t.slice(0, -1) }); return; }
                ctx = 'p';
            }
            para.push(t);
        });
        flush();
        if (code && code.length) out.push({ k: 'code', t: code.join('\n') });
        return out;
    }

    /* README прямо в окне плагина: текст грузится асинхронно (jsDelivr), кладётся блоками-«селекторами» и кешируется на сессию */
    var RD_CACHE = {};
    /* GitHub-style heading anchor: lower case, punctuation dropped, spaces to '-' */
    function mdSlug(t) { return (t + '').toLowerCase().trim().replace(/[^a-z0-9\u0400-\u04ff _-]/g, '').replace(/ /g, '-'); }
    /* p.rd_anchor (a slug or the heading text): only the plugin's own section of a shared README, from that heading to the next one of the same or higher level */
    function rdSection(bl, anchor) {
        var a = mdSlug((anchor + '').replace(/^#/, '')), at = -1, i;
        for (i = 0; i < bl.length && at < 0; i++) if (bl[i].k === 'h' && mdSlug(bl[i].t) === a) at = i;
        if (at < 0) return null;
        for (i = at + 1; i < bl.length; i++) if (bl[i].k === 'h' && bl[i].l <= bl[at].l) break;
        return { blocks: bl.slice(at, i), slug: a };
    }
    /* one parsed Markdown block (mdBlocks) as a DOM node */
    function mdNode(b, plain) {
        var t = b.t.length > 1500 ? b.t.slice(0, 1499) + '…' : b.t, d;
        if (b.k === 'h') d = el('div', 'hub-md__i hub-md__h' + b.l);
        else if (b.k === 'li') { d = el('div', 'hub-md__i hub-md__li'); d.style.marginLeft = (b.d * 1.2) + 'em'; d.appendChild(el('span', 'hub-md__n', b.n + ' ')); }
        else d = el('div', 'hub-md__i hub-md__' + b.k);
        if (b.k === 'code') d.textContent = t; else d.appendChild(mdInline(t, plain));
        return d;
    }
    /* a description text in the plugin window (own / auto / header comment / lampaguide): a one-line text stays one plain line
       as before, a multi-line one gets paragraphs, lists, headings and inline code through the README parser (text nodes only) */
    function textNode(txt, label) {
        txt = (txt == null ? '' : txt + '').replace(/\r/g, '');
        var multi = txt.trim().indexOf('\n') >= 0, d = el('div', 'hub-rd__l hub-rd__full' + (multi ? ' hub-md hub-md--text' : ''));
        if (label) d.appendChild(el('span', 'hub-dlabel', label));
        if (!multi) d.appendChild(document.createTextNode(txt));
        /* a 'Описание:' heading inside the text repeats the block title — dropped */
        else mdBlocks(txt, true).forEach(function (b) {
            if (b.k === 'h' && /^(описание|опис|description)$/i.test(b.t.trim())) return;
            var n = mdNode(b, true); n.className += ' selector'; d.appendChild(n);
        });
        return d;
    }
    function readmeNodes(txt, p) {
        var box = el('div', 'hub-rd hub-md'), n = 0, size = 0, bl = mdBlocks(txt), sec = p.rd_anchor ? rdSection(bl, p.rd_anchor) : null;
        box.appendChild(el('div', 'hub-rd__t', sec ? 'README (раздел плагина)' : 'README'));
        (sec ? sec.blocks : bl).forEach(function (b) {
            if (n > 250 || size > 24000) return;
            var d = mdNode(b);
            d.className += ' selector';
            box.appendChild(d); n++; size += Math.min(b.t.length, 1500);
        });
        if (!n) box.appendChild(el('div', 'hub-rd__l', 'README пустой или не содержит текста.'));
        else box.appendChild(el('div', 'hub-rd__l hub-rd__note', 'Показан текст README (без картинок и ссылок). Полный — ' +
            (sec && p.repo ? 'https://github.com/' + p.repo + '#' + sec.slug : (p.homepage || p.repo)) + '.'));
        return [box];
    }
    function loadReadme(p, done) {
        if (RD_CACHE[p.rd] != null) return done(RD_CACHE[p.rd]);
        http('https://cdn.jsdelivr.net/gh/' + p.rd, { timeout: 12000 }, function (txt) { RD_CACHE[p.rd] = txt; done(txt); }, function () { done(null); });
    }

    function showDetail(p, back) {
        var inst = installedMap()[p.id], pr = p.probe || {};
        var where = inst ? (inst.cub ? 'CUB' + (inst.local ? ' + локально' : '') : 'локально') : '';
        var hist = history().filter(function (h) { return h.id === p.id; }).slice(0, 8);
        var html = $('<div class="about hub-detail"></div>');
        var btns = $('<div class="hub-btns"></div>');
        function btn(t, fn) {
            var b = $('<div class="simple-button selector" style="margin:.3em .6em .3em 0"></div>').text(t);
            b.on('hover:enter', fn); btns.append(b);
        }
        /* закрыть диалог сразу и обновить карточку на месте: без перерисовки страницы */
        function finish(rm) { Lampa.Modal.close(); setTimeout(function () { refreshCards(); if (page) page.after(rm === true); syncReload(); back && back(); }, 30); }
        function finishRm() { finish(true); }
        if (!inst) { if (!isBlocked(p.url)) { btn('Установить', function () { install(p, finish); }); if (cubLogged()) btn('Установить в CUB', function () { installCub(p, finish); }); } }
        else {
            btn(inst.status ? 'Выключить' : 'Включить', function () { toggle(p, finish); });
            if (!inst.cub && cubLogged() && !isBlocked(p.url)) btn('Установить в CUB', function () { installCub(p, finish); });
            btn('Удалить', function () { uninstall(p, finishRm); });
        }
        btn('Копировать адрес', function () { try { Lampa.Utils.copyTextToClipboard(p.url, function () { noty('Адрес скопирован'); }, function () { noty(p.url); }); } catch (e) { noty(p.url); } });
        html.append(btns);
        if (!inst && isLoaded(p)) {
            var ld = el('div', 'hub-rd__l hub-rd__note', 'Подключён другим плагином. Ищу, каким…'); html.append(ld);
            findLoaders(p, function (arr) {
                if (!arr.length) { ld.textContent = 'Подключён не через «Расширения» и не через CUB; какой плагин его загружает, определить не удалось.'; return; }
                ld.textContent = 'Подключает: ' + arr.map(ldName).join(', ') + '. Отдельно его не выключить: он подгружается при каждом запуске, поэтому можно выключить плагин, который его подключает.';
                arr.forEach(function (e) { btn('Выключить ' + ldName(e), function () { toggle({ id: e.key, name: ldName(e) }, finish); }); });
                try { Lampa.Modal.toggle(); } catch (e) { /* the new buttons join the window's navigation */ }
            });
        }
        if (isBlocked(p.url)) html.append(el('div', 'hub-rd__note hub-rd__l', 'Lampa не загружает плагины с этого адреса (чёрный список Lampa), поэтому установить его нельзя.'));
        if (inst && inst.cub && !inst.local) html.append(el('div', 'hub-rd__note hub-rd__l', 'Установлен через CUB — «Удалить» уберёт его и из аккаунта CUB (неофициальный запрос к API cub.red).'));

        /* detail-only fields come from details.json: the window opens at once and those rows are filled when it arrives */
        var hasDet = detState === 2, opened = false;
        if (hasDet) applyDetails(p);
        var st = statFresh(p.url), trusted = isTrusted(p);
        var src = el('div', 'hub-rd__l'); src.appendChild(fav(p.domain || (p.url.split('/')[2] || ''))); src.appendChild(document.createTextNode(p.domain || p.url));
        var trSrc = (p.sources || []).filter(function (x) { return TRUSTED.indexOf(x) >= 0; }).join(', ');
        var tr = trusted && isRisk(p) ? el('div', 'hub-rd__l hub-flag--risk', 'Есть в доверенных источниках (' + trSrc + '), но проверка кода нашла подозрительное')
            : trusted ? el('div', 'hub-rd__l hub-flag--ok', '✔ Доверенный источник: плагин есть в ' + trSrc)
            : el('div', 'hub-rd__l', 'Не из доверенных источников' + (p.found ? ' — найден автопоиском в GitHub' : ''));
        var slot = $('<div class="hub-rdslot"></div>'), gslot = $('<div class="hub-ghslot"></div>'), gb = githubBlock(p);
        if (gb) gslot.append(gb);
        /* live load check: in the window it runs for any plugin (cards of not installed ones show the build probe) */
        var stRow = el('div', 'hub-rd__l'), stVal = document.createTextNode(st ? st.code + ' · ' + st.txt : 'проверяю…');
        stRow.appendChild(el('span', 'hub-rd__k', 'Проверка загрузки: ')); stRow.appendChild(stVal);
        if (!st) statCheck(p.url, p.probe, function (r) { stVal.nodeValue = r.code + ' · ' + r.txt; }, p);
        /* blocks added after Modal.open: Lampa bound hover:focus only to the content it was opened with */
        function late(node) {
            if (!opened) return;
            /* кнопки остаются на месте (Modal.update пересоздал бы содержимое и потерял бы их обработчики): подключаем только новые блоки */
            try {
                if (!document.body.contains(node[0])) return;
                node.find('.selector').on('hover:focus', function (e) { Lampa.Modal.scroll().update($(e.target)); });
                /* no argument: Modal refocuses its last focused element (or the first button);
                   toggle(true) made Lampa call Navigator.focus(true) and focus vanished */
                Lampa.Modal.toggle();
            } catch (e) { /* закрыто */ }
        }
        function fill(txt) {
            slot.empty();
            if (txt == null) slot.append(block('README', ['Не удалось загрузить README (' + p.rd + ').']));
            else readmeNodes(txt, p).forEach(function (n) { slot.append(n); });
        }
        /* lampaguide feature list: detail-only (details.json), so it may arrive after the window opened */
        var lslot = $('<div class="hub-lslot"></div>');
        function ldescr() { lslot.empty(); if (p.ldescr) lslot.append(block('Возможности (lampaguide)', [textNode(p.ldescr)])); }
        ldescr();
        /* the plugin's own picture (p.img) large, so a TV shows what is on it; the shared repo cover stays small */
        var pic = p.img || p.cover;
        if (pic) { var im = el('img', 'hub-pic' + (p.img ? ' hub-pic--own' : '')); im.onload = function () { if (im.naturalWidth < 200) im.className = 'hub-pic'; else if (!OBJ_FIT && p.img) im.className += ' hub-pic--nofit'; }; im.onerror = function () { if (im.parentNode) im.parentNode.removeChild(im); }; im.src = pic; html.append(im); }
        var own = p.descr && textNode(p.descr), twin = null, auto = null;
        /* dsrc 'twin': the text was taken from the original plugin this one copies (descr_from) */
        if (own && p.dsrc === 'twin') {
            var dn = p.descr_from && (buildCatalog().filter(function (x) { return x.id === p.descr_from; })[0] || {}).name;
            twin = el('div', 'hub-rd__l hub-rd__note', 'Описание с оригинала' + (dn ? ': ' + dn : ''));
        }
        if (!p.descr && p.adescr) auto = textNode(p.adescr, 'автоописание');
        var nslot = $('<div class="hub-nslot"></div>');
        function news() {
            loadNews(p, function (list) {
                if (!list || !list.length || !document.body.contains(html[0])) return;
                nslot.empty().append(block('Что нового (последние коммиты)', list)); late(nslot);
            });
        }
        [
            block('Описание', [own, twin, auto, p.about && p.about !== p.descr && textNode(p.about)].concat(hintRows(p))),
            lslot,
            block('Источник', [src, tr, kv('Адрес', p.url), kv('Зеркала', (p.mirrors || []).join(', ')), kv('Найден в', (p.sources || []).join(', ')),
                kv('На lampaguide', p.status), kv('Страница', p.page)]),
            scanBlock(p),
            gslot,
            block('Связанные плагины', relatedRows(p, back)),
            nslot,
            block('Состояние', [freshRow(p), kv('Версия', p.version), kv('Обновлён', p.updated), kv('Автор', p.author), kv('Категория', p.group), kv('Теги', tagsOf(p).join(', ')),
                kv('Теги GitHub', (p.topics || []).map(function (t) { return '#' + t; }).join(' ')),
                compatRow(p),
                kv('Установка', inst ? (inst.status ? 'установлен, включён' : 'установлен, выключен') + ' (' + where + ')' : 'не установлен'),
                stRow, kv('Размер', pr.size ? Math.round(pr.size / 1024) + ' КБ' : ''),
                kv('Другие названия', (p.alt_names || []).join(', ')), kv('Проверен в сборке', pr.checked)]),
            hist.length ? block('История', hist.map(function (h) { return h.date + ' — ' + (TYPE_TXT[h.type] || h.type) + (h.version ? ' (v' + h.version + ')' : '') + (h.extra && h.extra.from ? ' ' + h.extra.from + ' → ' + h.extra.to : ''); })) : null
        ].forEach(function (b) { if (b) html.append(b); });
        var rdOn = false;
        function readme() {
            if (!p.rd || rdOn) return;
            rdOn = true;
            html.append(slot);  /* README длинный — в самом конце */
            if (RD_CACHE[p.rd] != null) { fill(RD_CACHE[p.rd]); late(slot); }
            else {
                slot.append(block('README', ['Загружаю README…']));
                late(slot);
                loadReadme(p, function (txt) { fill(txt); late(slot); });
            }
            /* внутри README стрелки вверх/вниз сдвигают фокус примерно на полэкрана, а не на одну строку */
            var halfPage = function (e) {
                if (!document.body.contains(slot[0])) return document.removeEventListener('keydown', halfPage, true);
                var dir = e.keyCode === 40 || e.key === 'ArrowDown' ? 1 : e.keyCode === 38 || e.key === 'ArrowUp' ? -1 : 0;
                if (!dir) return;
                var lines = slot.find('.hub-md__i.selector').toArray(), cur = -1, i;
                for (i = 0; i < lines.length; i++) if (lines[i].classList.contains('focus')) cur = i;
                if (cur < 0) return;
                var top = lines[cur].getBoundingClientRect().top, step = window.innerHeight / 2, to = -1;
                if (dir > 0) {
                    if (cur === lines.length - 1) return;
                    for (i = cur + 1; i < lines.length; i++) { to = i; if (lines[i].getBoundingClientRect().top - top >= step) break; }
                } else {
                    if (cur === 0) return;
                    for (i = cur - 1; i >= 0; i--) { to = i; if (top - lines[i].getBoundingClientRect().top >= step) break; }
                }
                e.preventDefault(); e.stopImmediatePropagation();
                Lampa.Controller.collectionFocus(lines[to], Lampa.Modal.render()[0]);
            };
            document.addEventListener('keydown', halfPage, true);
        }
        readme();
        Lampa.Modal.open({ title: p.name, html: html, size: p.rd ? 'large' : 'medium', onBack: function () { Lampa.Modal.close(); setTimeout(function () { back && back(); }, 30); } });
        opened = true;
        news();
        if (!hasDet) withDetails(function () {
            /* no entry or the window is already closed: it stays without those rows */
            if (!applyDetails(p) || !document.body.contains(html[0])) return;
            var g = githubBlock(p);
            gslot.empty();
            if (g) { gslot.append(g); late(gslot); }
            if (p.ldescr) { ldescr(); late(lslot); }
            if (p.rd && !rdOn) {
                try { Lampa.Modal.render().removeClass('modal--medium').addClass('modal--large'); } catch (e) { /* ignore */ }
                readme();
            }
        });
    }

    function showSources(back) {
        var c = cache(), s = settings();
        var items = STORES.concat((s.stores || []).map(function (u, i) { return { name: 'custom' + (i + 1), url: u }; })).map(function (st) {
            var r = c.sources[st.name], seedS = (SEED && SEED.sources || []).filter(function (x) { return x.name === st.name; })[0];
            var state = r ? (r.ok ? '✓ ' + r.count + ' шт., ' + new Date(r.ts).toISOString().slice(0, 10) : '✗ ' + r.err) : (seedS ? 'из сборки: ' + seedS.count + ' шт. (' + (SEED.generated || '') + ')' : 'ещё не обновлялся');
            return { title: st.name, subtitle: state + '\n' + st.url };
        });
        var gh = buildCatalog(), ghn = gh.filter(function (p) { return (p.sources || []).indexOf('github') >= 0; }).length, grn = gh.filter(function (p) { return p.repo; }).length;
        /* c.sources.github: the last search run (ok, or why it failed) */
        var gs = c.sources.github, gst = gs ? (gs.ok ? '✓ ' : '✗ ' + (gs.err || 'ошибка') + ', ') + new Date(gs.ts).toISOString().slice(0, 10) + '; ' : '';
        items.push({ title: 'github', subtitle: gst + 'автопоиск ' + (s.github ? 'вкл' : 'выкл') + ': найдено ' + ghn + ' шт.; исходник на GitHub известен у ' + grn + ' из ' + gh.length +
            '\nhttps://github.com/search?q=lampa+plugin&type=code' });
        Lampa.Select.show({ title: 'Источники', items: items, onBack: back, onSelect: function () { back(); } });
    }

    function maskToken(t) { t = t + ''; return t.length > 8 ? '••••' + t.slice(-4) : '••••'; }
    /* sel: the item to keep focus on when the list is shown again after a change */
    function showSettings(back, sel) {
        var s = settings();
        /* on/off settings are native checkboxes: toggled in place, the list stays open and keeps focus */
        var check = function (a) { s[a.k] = !!a.checked; saveSettings(s); };
        var items = [
            { title: 'Автопоиск в GitHub', k: 'github', checkbox: true, checked: !!s.github, onCheck: check },
            { title: 'Автообновление: ' + (s.auto ? 'раз в ' + s.interval + ' ч' : 'выкл'), k: 'auto' },
            { title: 'GitHub-токен: ' + (s.token ? maskToken(s.token) : 'нет (лимит 60 запросов/час)'), k: 'token',
                subtitle: 'Лучше fine-grained токен: доступ только к публичным репозиториям (Public repositories, read-only), без прав. ' +
                    'Токен хранится в настройках Lampa и попадает в её бэкап' },
            s.token ? { title: 'Удалить токен', k: 'token_del' } : null,
            { title: 'Свой GitHub-запрос: ' + (s.query || 'нет'), subtitle: 'например: topic:lampa-plugin language:JavaScript stars:>2', k: 'query' },
            { title: 'Свой магазин (адрес JSON или store.js)', subtitle: 'Добавлено: ' + (s.stores.length ? s.stores.join(', ') : 'нет'), k: 'store' },
            { title: 'Очистить свои магазины', subtitle: 'адреса и всё, что из них загружено', k: 'clear' },
            { title: 'Скрывать найденное в GitHub в общем каталоге', k: 'hide_github', checkbox: true, checked: !!s.hide_github, onCheck: check },
            { title: 'Скрывать подозрительные', subtitle: 'плагины, где проверка кода нашла подозрительное; установленные остаются видны', k: 'hide_risk',
                checkbox: true, checked: !!s.hide_risk, onCheck: check }
        ].filter(Boolean);
        items.forEach(function (it) { if (it.k === sel) it.selected = true; });
        Lampa.Select.show({
            title: 'Настройки хаба', items: items, onBack: back,
            onSelect: function (a) {
                var again = function (k) { saveSettings(s); setTimeout(function () { showSettings(back, k || a.k); }, 10); };
                var ask = function (title, val, cb) { Lampa.Input.edit({ title: title, value: val || '', free: true, nosave: true }, function (v) { cb(v); again(); }); };
                if (a.k === 'auto') { if (!s.auto) s.auto = true; else if (s.interval === 24) s.interval = 6; else if (s.interval === 6) s.interval = 72; else { s.auto = false; s.interval = 24; } again(); }
                /* the field starts empty, so the token is never shown in clear text; empty input keeps the old one */
                else if (a.k === 'token') ask('GitHub fine-grained token (только чтение публичных репозиториев)', '', function (v) { v = (v || '').trim(); if (v) s.token = v; });
                else if (a.k === 'token_del') { s.token = ''; noty('Токен удалён'); again('token'); }
                else if (a.k === 'query') ask('GitHub search query', s.query, function (v) { s.query = (v || '').trim(); });
                else if (a.k === 'store') ask('URL магазина', '', function (v) { v = (v || '').trim(); if (validUrl(v)) { if (s.stores.indexOf(v) < 0) s.stores.push(v); } else if (v) noty('Некорректный адрес'); });
                else if (a.k === 'clear') {
                    /* custom stores are numbered by position, so their cached records and status go too */
                    var c = cache(), re = /^custom\d+$/;
                    c.raw = c.raw.filter(function (r) { return !re.test(r.source || ''); });
                    each(c.sources, function (v, n) { if (re.test(n)) delete c.sources[n]; });
                    saveCache(c);
                    s.stores = []; again();
                }
            }
        });
    }

    function runRefresh() {
        if (refreshing) return noty('Уже обновляется: ' + (progSub() || '…'));
        noty('Обновляю каталог…');
        refresh({ deep: true }, function (err, r) {
            if (err === 'busy') noty('Уже обновляется');
            else if (r) noty('Готово: ' + r.total + ' плагинов, новых ' + r.nNew + ', обновлений версий ' + r.nUpd + ', источников OK ' + r.ok + (r.bad ? ', недоступно ' + r.bad : ''));
            if (page) page.rebuild(true);
        });
    }

    /* ------------------------------------------------------------------ settings folder + boot */
    var ICON = '<svg viewBox="0 0 44 44" fill="none" xmlns="http://www.w3.org/2000/svg"><rect width="19" height="19" rx="2" fill="white"/><rect x="25" width="19" height="19" rx="2" fill="white"/><rect y="25" width="19" height="19" rx="2" fill="white"/><rect x="25" y="25" width="19" height="19" rx="2" stroke="white" stroke-width="3"/></svg>';

    /* Вставляет папку в главное меню настроек; вызывается на старте и при каждом открытии настроек,
       поэтому переживает пересборку списка. Место: после «Расширения» (на виду, а не за десятком папок других плагинов),
       иначе после «Остальное», иначе в конец списка папок. */
    function addFolder(body) {
        var main = Lampa.Settings.main && Lampa.Settings.main(), host = body || (main && main.render());
        if (!host || !host.length) return false;
        var field = host.find('[data-component="lampa_hub"]');
        if (!field.length) {
            field = $('<div class="settings-folder selector" data-component="lampa_hub" data-static="true"><div class="settings-folder__icon">' + ICON +
                '</div><div class="settings-folder__name">Хаб расширений</div></div>');
            var anchor = host.find('[data-component="plugins"]');
            if (!anchor.length) anchor = host.find('[data-component="more"]');
            if (!anchor.length) anchor = host.find('.settings-folder').last();
            if (!anchor.length) return false;
            anchor.after(field);
            if (main) main.update();
        }
        field.off('hover:enter').on('hover:enter', function () { showMain(); });
        return true;
    }

    var booted = false;
    function boot() {
        if (booted) return;
        booted = true;
        try { addFolder(); } catch (e) { /* the open listener below retries */ }
        Lampa.Settings.listener.follow('open', function (e) {
            if (e.name === 'main') { try { addFolder(e.body); } catch (x) { /* ignore */ } }
        });
        var s = settings(), c = cache();
        if (s.auto && (!c.ts || Date.now() - c.ts > s.interval * 3600e3)) setTimeout(function () { bgRefresh(3); }, 15000);
    }

    /* Background refresh at start: CI rebuilds the catalog every 6 h, so only a build older than 12 h is worth it,
       and then only the stores (no GitHub search, no plugin downloads); never while the player is open. */
    var BG_SEED_AGE = 12 * 3600e3;
    function seedTime() {   /* generated_at 'YYYY-MM-DDTHH:MM:SSZ', else generated 'YYYY-MM-DD' (UTC midnight); 0 = unknown */
        var m = SEED && ((SEED.generated_at || SEED.generated || '') + '').match(/^(\d{4})-(\d\d)-(\d\d)(?:T(\d\d):(\d\d)(?::(\d\d))?)?/);
        return m ? Date.UTC(+m[1], m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0), +(m[6] || 0)) : 0;
    }
    function playerOpen() { try { return !!(Lampa.Player && Lampa.Player.opened && Lampa.Player.opened()); } catch (e) { return false; } }
    function bgRefresh(tries) {
        if (playerOpen()) { if (tries > 0) setTimeout(function () { bgRefresh(tries - 1); }, 600000); return; }
        withSeed(function () {
            if (Date.now() - seedTime() < BG_SEED_AGE) return;
            if (playerOpen()) { if (tries > 0) setTimeout(function () { bgRefresh(tries - 1); }, 600000); return; }
            refresh({ quiet: true, bg: true }, function () { if (page) page.rebuild(true, true); });
        }, true);
    }

    window.lampa_hub = { version: HUB_VERSION, catalog: function (cb) { if (!cb) return buildCatalog(); withSeed(function () { cb(buildCatalog()); }, true); }, refresh: refresh, history: history, open: showMain, key: keyOf };

    /* The 'ready' event can be missed (the hub script is injected late, by the host app's own loader),
       so besides the event also poll appready / Settings, and keep re-adding the folder for a minute. */
    function ready() { return window.appready || (Lampa.Settings && Lampa.Settings.main && $('.settings-folder').length); }
    if (ready()) boot();
    else {
        Lampa.Listener.follow('app', function (e) { if (e.type === 'ready') boot(); });
        var waited = setInterval(function () { if (ready()) { clearInterval(waited); boot(); } }, 500);
        setTimeout(function () { clearInterval(waited); }, 120000);
    }
    var tries = 0, keep = setInterval(function () {
        if (++tries > 30) return clearInterval(keep);
        try { if (booted) addFolder(); } catch (e) { /* ignore */ }
    }, 2000);
})();
