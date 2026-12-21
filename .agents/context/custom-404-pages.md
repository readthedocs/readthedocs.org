# Custom 404 pages in El Proxito

Pull requests: #13625, #13627

## What it is

When a documentation page doesn't exist, El Proxito's 404 handler serves the project's own `404.html` (or `404/index.html`) if it has one.
The handler finds out whether the page exists from the database, reads its body from storage with a single request, and keeps the body in a cache on the web server's local disk.

## Decisions

### Eric

- Read the page with one S3 request instead of three (#13625).
  The early `HeadObject` only protects against a missing file, and he is confident the file is there; logs showed it missing in fewer than 0.02% of reads.
- The goal of the cache is to make large crawl spikes cheaper: thousands of missing URLs on one project all return the same page.
- Start with a cache on local disk (#13627) because it is the cheapest and easiest option.
  CDN caching of 404 responses and a shared cache are deliberately not part of this.
- A briefly outdated 404 page is acceptable.
- Avoid schemes that need explicit cache invalidation.

## Implementer's calls

- The cache key is the `HTMLFile` id plus `Version.modified`, so nothing is ever invalidated.
- Django's `FileBasedCache`, created directly, not through `CACHES`: production settings replace `CACHES`, and a missing alias would break Proxito on import.
- One day timeout and 1,000 entries per server.
- `RTD_CUSTOM_404_CACHE_DIR` defaults to a directory under the temp directory; `None` turns the cache off.
- `read_file()` doesn't pass object parameters to `GetObject`, since none are set for build media.

## Known gaps

- Not measured against real S3 or in production.
- The body is still read from S3 once per server for each page.
- Each 404 still runs the docs view, misses in S3 through nginx, and then runs this handler.

## Map of the code

- `readthedocs/proxito/views/serve.py`: `custom_404_cache` and `ServeError404Base._get_custom_404_page`.
- `readthedocs/storage/mixins.py` and `s3_storage.py`: `read_file()`.
- `readthedocs/projects/tasks/search.py`: `IndexFileIndexer` creates the `HTMLFile` rows the handler relies on.

## Traps

- `ImportedFile.build` is not a build id. It is a per-version counter that restarts when the rows are deleted, so it can't be a cache key.
- `index_build` runs on the `reindex` queue and can lag well behind the build. The version is updated right after upload, which is why `Version.modified` is in the key.
- Many tests return mock bodies from storage, which can't be pickled, so test settings turn the cache off.
- Proxito test classes need `PUBLIC_DOMAIN` overridden, or `project.readthedocs.io` resolves as a custom domain.

## How to check

```bash
tox -e proxito -- -k custom_404
tox -e py314 -- -k read_file --nomigrations
```

Business has its own tests in `readthedocsinc/proxito/tests/test_serve_custom_404.py`.
