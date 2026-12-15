# readthedocs.org

The main Django application.
Most of the dashboard's templates, CSS and JavaScript are in ext-theme (https://github.com/readthedocs/ext-theme/).

**Technology Stack:**

- Django web framework
- Docker and Docker Compose for development
- PostgreSQL database
- Elasticsearch for search
- Redis for caching and Celery for background tasks

## Running tests locally

Tests do **not** require Docker — they run via `tox` with SQLite and `readthedocs.settings.test`.
Docker Compose is only for the development server.

```bash
# Validate migrations (run after any migration change)
tox -e migrations

# Run linting and formatting checks
tox -e pre-commit

# Run the main test suite (search, proxito, and embed_api tests are excluded by default)
tox -e py314 -- --nomigrations

# Run tests matching a keyword (faster) — use -k because --pyargs readthedocs is hardcoded
tox -e py314 -- -k "<keyword>" --reuse-db --nomigrations

# Run only search tests (requires Elasticsearch sidecar in CI, skip locally unless available)
tox -e search
```

- Keep the test DB warm with `--reuse-db` to speed up runs.

## Migration validation

Always run `tox -e migrations` after adding or modifying migration files. This runs
`manage.py makemigrations --check --dry-run` and catches missing or inconsistent migrations
before they cause `IntegrityError` failures at deploy time.
