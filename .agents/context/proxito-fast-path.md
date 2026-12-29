# Proxito fast path

Pull requests: #13629.

## What it is

`readthedocs.proxito.fastpath.FastPath` wraps the WSGI application and answers requests for a page of a public version without running Django's middleware, URL resolver or ORM.
It replays what Django itself answered for another page of the same project, from a record kept in the cache for five minutes, and passes every other request to Django.
It is off by default (`RTD_PROXITO_FAST_PATH`) and only answers on Community.

## Decisions

### Eric

- The goal is to "try to speed up the hot path in proxito and start rearchitecting for a possible worker move".
  The record is plain data so that a worker in front of Django could read it later.
- Keep the diff small. A first version with a table, a migration, signals and a task (829 lines) was "still a huge diff"; the cache replaced them.
- No Go service, no SQLite file synced to each host ("those ops are bad"), no Redis store of its own ("why not Postgres directly").
- The fast path doesn't do work that belongs elsewhere: it was "setting a bunch of headers and doing a bunch of work that I would normally expect Nginx or someone else to do".
  It now replays the headers Django sent instead of computing them.
- "Simplify it as much as possible", then "keep hill climbing" on simplicity and functionality.

## Implementer's calls

- Records expire after five minutes and nothing invalidates them.
  A version made private, a new forced redirect or a changed header takes that long to apply.
- Translations and subprojects are answered, each from its own record, keyed by the path its pages start with.
- Projects with forced redirects, custom prefixes or old language codes, pull request builds and all of Business always go to Django.
- The redirect from `/` to the default version is not answered: the CDN already caches it.
- Requests answered here are named `readthedocs.proxito.fastpath:FastPath` in New Relic.

## Open questions

- The share of production page views it answers. It depends on the cache hit rate across the long tail of domains, and is only known once the setting is on for Community.
- Whether production runs gunicorn under `newrelic-admin`, which the transaction name relies on.

## Known gaps

- Requests it answers skip Django's request logging.
- Custom 404 pages, user redirects and Business are not covered.

## Map of the code

- `readthedocs/proxito/fastpath.py`: the wrapper, `build_record` (what Django tells it about a project) and `serve` (the answer).
- `readthedocs/proxito/middleware.py`: `offer_fast_path_record` hands `build_record`'s result to the wrapper through the WSGI environ.
- `readthedocs/wsgi.py`: wraps the application when the setting is on.
- `readthedocs/proxito/tests/conftest.py`: gives every request the proxito tests make to the fast path and compares its headers with Django's.

## Traps

- nginx serves private Business docs through the same internal location, so it can't set CORS or `CDN-Cache-Control` for every file.
- A project with `custom_subproject_prefix` must stay excluded: a single version project's record matches every path, and would swallow its subprojects.
- A cache failure must never fail the request: both the lookup and the write fall back to Django.
- `conftest.py` samples the record from the response it checks, so header logic that differs between pages is only caught by `test_fastpath.py`.

## How to check

```bash
tox -e proxito
```
