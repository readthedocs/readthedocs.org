# CI speed

Pull requests: the one that adds this file.

## What it is

Changes to how CircleCI runs the checks and tests so a pull request is ready to merge sooner.
The baseline is the 31 pull requests merged from 2026-12-15 to 2026-12-28: 6.9 minutes from push to the last check, 14.3 machine minutes per push.

## Decisions

### Eric

- The telemetry database is going to be deleted, so CI does not migrate it.
- Measure before changing anything, and keep a change only if real CI runs show it is faster.
- Don't remove security scans or tests for payments and login to save time.
- Keep coverage as it is for now: the `coverage-report` job stays. A change that uploaded coverage from each test job was taken out at his request.
- One pull request for these four changes. He accepted the proposal to run them together after first seeing them as separate ones.

## Implementer's calls

- Only the `migrate --database telemetry` step is gone. The `telemetry` entry in the test settings and the router stay until the database is removed, because tests still write `BuildData`.
- `set_builder_scale_in_protection` is patched in `BuildEnvironmentMocker` and not through an environment variable, so plain `pytest` runs get it too.
- `tests-search` and `tests-embedapi` start on push. They used to wait so a broken build would not start Elasticsearch.
- Migrations have their own job with the docs-only skip.

## Known gaps

- Coverage does not reach Codecov: the upload logs `Token required because branch is protected` with an empty token, on `main` too, and the step does not fail the job. It needs `CODECOV_TOKEN` in the CircleCI project.
- `migrate` takes about 105 seconds of CPU in Django's migration state rendering (441 migrations). Only squashing migrations would shorten it.
- The two telemetry migrations are not applied in CI.

## Map of the code

- `.circleci/config.yml`: every job starts on push; only `coverage-report` waits, for the three test jobs it combines.
- `tox.ini`: the `migrations` environment.
- `readthedocs/projects/tests/mockers.py`: what the build task tests mock.

## Traps

- A boto3 client created with no region asks the EC2 metadata service for one. On CircleCI that waits about 2 seconds, on a laptop it fails at once, so the cost only shows in CI. It made about 60 build task tests take 4 seconds each.
- More CPUs did not help the `tests` job (8 vCPUs, same time) while those waits were there.

## How to check

- Slow tests in CI: push a scratch branch that runs `tox -e py314 -- --durations=80 --durations-min=0.5`.
- Job and step times are readable without a token: `https://circleci.com/api/v1.1/project/github/readthedocs/readthedocs.org/<job_number>`.
