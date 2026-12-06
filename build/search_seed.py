"""Refresh build/search-seed.json.gz from the search pages of a full local run (dist/probe-cache.json).

Run after `GITHUB_TOKEN=$(gh auth token) python3 -I build/build.py`: a personal token fetches every code search page,
the Actions token gets rate limited before the first one. build.py merges the seed into its cache (newer page wins).
"""
import gzip, json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
src = os.path.join(ROOT, 'dist', 'probe-cache.json')
dst = os.path.join(ROOT, 'build', 'search-seed.json.gz')
pages = json.load(open(src, encoding='utf-8')).get('search') or {}
if not pages:
    sys.exit('no search pages in %s' % src)
with gzip.GzipFile(dst, 'wb', mtime=0) as f:  # mtime 0: the same pages give the same bytes, no noise in git
    f.write(json.dumps(pages, ensure_ascii=False, separators=(',', ':'), sort_keys=True).encode('utf-8'))
print('%d search pages -> %s (%d bytes)' % (len(pages), dst, os.path.getsize(dst)))
