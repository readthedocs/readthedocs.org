"""
Settings for dashboard previews of a pull request.

One process, SQLite baked into the image, no Celery workers, no builds.
"""

import os

from .test import CommunityTestSettings


class DisableMigrations(dict):
    def __contains__(self, item):
        return True

    def __getitem__(self, item):
        return None


class CommunityPreviewSettings(CommunityTestSettings):
    PRODUCTION_DOMAIN = os.environ.get("RTD_PRODUCTION_DOMAIN", "localhost:8000")
    PUBLIC_DOMAIN = PRODUCTION_DOMAIN
    PUBLIC_API_URL = f"https://{PRODUCTION_DOMAIN}"
    SESSION_COOKIE_DOMAIN = None
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

    # Create tables straight from the models, like ``pytest --nomigrations``.
    MIGRATION_MODULES = DisableMigrations()

    @property
    def TEMPLATES(self):  # noqa
        templates = super().TEMPLATES
        templates[0]["DIRS"].insert(0, os.path.join(self.SITE_ROOT, "dockerfiles/preview/templates"))
        return templates

    @property
    def CSP_STYLE_SRC(self):  # noqa
        return super().CSP_STYLE_SRC + ["https://cdnjs.cloudflare.com"]

    @property
    def CSP_FONT_SRC(self):  # noqa
        return super().CSP_FONT_SRC + ["https://cdnjs.cloudflare.com"]


CommunityPreviewSettings.load_settings(__name__)
