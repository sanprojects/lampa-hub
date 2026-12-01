# Lampa Hub — one store for all Lampa plugins

**Install in Lampa:** Settings → Extensions → Add plugin →

```
https://sanprojects.github.io/lampa-hub/lampa-hub.js
```

![Lampa Hub page in Lampa](docs/hub.png)

The hub merges five plugin stores and plugins found on GitHub into one catalog without duplicates, and shows it as a page styled like Lampa's own «Расширения».

## What you get

- **All stores in one list** — lampaplugins, skaztv, k03mad, bylampa, lampaguide, plus GitHub auto-discovery.
- **No duplicates** — one card per plugin, merged by normalized URL; version copies and mirrors fold into it.
- **Descriptions everywhere** — from the store, the script header or manifest, the README, or a short auto-description.
- **Safety hints** — `trusted` mark for store plugins and a static code scan (`ok` / `warn` / `risk`); a heuristic, not a guarantee.
- **Categories and tags** — one category per plugin on the left, plus a «Теги» block: a plugin can carry several tags (ratings, subtitles, TorrServer, themes…), found by keywords in its name, file name, topics and description; tags with fewer than 10 plugins are hidden; search understands tags.
- **Live status** — `200 Рабочий`, `404 Ошибка`; a red `!` when Lampa failed to load an installed plugin.
- **History** — installs, removals, new versions and changed code of installed plugins.
- **One-press actions** — install, disable, remove, copy URL; plugins installed via CUB can be toggled and removed from the CUB account (unofficial `plugins/remove` call); a logged-in user also gets «Install to CUB» (`plugins/create`, same call as cub.red/plugins).

## How it works

```mermaid
flowchart LR
  S[5 plugin stores] --> B[build/build.py]
  G[GitHub search] --> B
  B --> C[dist/seed.json + catalog.json]
  B --> H[dist/lampa-hub.js]
  H -- opens the hub --> C
```

- **CI** — [.github/workflows/build.yml](.github/workflows/build.yml) rebuilds the catalog every 6 hours (`17 */6 * * *`) and deploys `dist/` to GitHub Pages.
- **Incremental builds** — `dist/probe-cache.json` is published next to `catalog.json` and holds, per plugin URL, its ETag / Last-Modified, body hash and everything derived from the body (scan, description, group, twin sketch), plus GitHub API answers with their ETags. The next build asks with `If-None-Match` / `If-Modified-Since`: an unchanged plugin (304 or the same body) is neither downloaded nor analysed again. Each entry is downloaded in full again after 7 days (plus a per-URL spread); a missing or broken cache, or a changed `build.py`, means a full build. The log line `probe: N fresh, M cached (304/same), K failed` and `probe` in `build-report.json` show how much was reused. GitHub code search pages are kept there too: the Actions token is throttled (HTTP 429) after a few pages, so each build fetches the stalest pages until the first 429 and takes the rest from the cache (pages younger than 14 days); `code_search` in `build-report.json` shows fetched / cached pages.
- **Lazy catalog** — Lampa loads the small `lampa-hub.js` on start; the ~2 MB catalog is fetched only when the hub is opened, then cached until it changes.

| Path | What |
|---|---|
| [build/build.py](build/build.py) | collects stores, dedupes, probes URLs, scans code, enriches from GitHub, bakes `dist/` |
| [plugin/lampa-hub.src.js](plugin/lampa-hub.src.js) | the hub UI (template; the build fills in the catalog URL) |
| `dist/lampa-hub.js` | the plugin you install |
| `dist/catalog.json` | the full catalog, also published on Pages |
| `dist/probe-cache.json` | the incremental-build cache the next build starts from |

## Build locally

```bash
python3 -I build/build.py               # full build: stores + GitHub (needs GITHUB_TOKEN for code search)
python3 -I build/build.py --no-github   # stores only, ~1 min
```

Flags: `--no-probe` skips downloading plugin scripts, `--no-search` skips GitHub code search, `--allow-shrink` publishes a catalog much smaller than the current one, `--full` ignores the probe cache and downloads every plugin again, `--cache PATH` starts from a local `probe-cache.json` (path or URL) instead of the published one.

**Check:** open `dist/catalog.json` — `plugins` holds ~2300 entries; `dist/lampa-hub.js` points to `seed.json?v=<hash>`.
