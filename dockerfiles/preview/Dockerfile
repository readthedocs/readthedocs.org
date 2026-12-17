# Dashboard preview of a pull request: the web app with a seeded SQLite database.
# Built by dockerfiles/preview/deploy.sh.
FROM python:3.14-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential git pkg-config libxml2-dev libxmlsec1-dev libxmlsec1-openssl \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9.5 /uv /bin/uv

WORKDIR /app
COPY requirements/pip.txt requirements/pip.txt
RUN uv pip install --system --no-cache -r requirements/pip.txt

ARG EXT_THEME_REF=main
RUN uv pip install --system --no-cache \
    "readthedocsext-theme @ git+https://github.com/readthedocs/ext-theme.git@${EXT_THEME_REF}"

# readthedocs-ext is private, so it's only installed when a token is passed.
ARG EXT_REF=main
RUN --mount=type=secret,id=github_token \
    if [ -s /run/secrets/github_token ]; then \
        git clone --quiet --depth 1 --branch "$EXT_REF" \
            "https://x-access-token:$(cat /run/secrets/github_token)@github.com/readthedocs/readthedocs-ext" /tmp/ext \
        && uv pip install --system --no-cache /tmp/ext && rm -rf /tmp/ext; \
    fi

COPY . .
# Same layout as the docker compose settings in ``docker-compose.override.yml``.
RUN cp dockerfiles/settings/preview.py readthedocs/settings/preview_docker.py
ENV DJANGO_SETTINGS_MODULE=readthedocs.settings.preview_docker
RUN python manage.py migrate --run-syncdb --noinput \
    && python manage.py migrate --run-syncdb --database telemetry --noinput \
    && DJANGO_SUPERUSER_PASSWORD=admin python manage.py createsuperuser --noinput --username admin --email admin@admin.com \
    && python manage.py loaddata test_data dockerfiles/preview/builds.json

EXPOSE 8000
CMD ["python", "manage.py", "runserver", "--insecure", "--noreload", "0.0.0.0:8000"]
