# Copied from .org

import django_dynamic_fixture as fixture
import pytest
from django.contrib.auth.models import User
from django.core.files.storage import storages
from django.test import TestCase

from readthedocs.builds.constants import LATEST
from readthedocs.projects.constants import PUBLIC, SSL_STATUS_VALID
from readthedocs.projects.models import Domain
from readthedocs.proxito.views import serve
from readthedocs.rtd_tests.utils import create_project


@pytest.mark.proxito
class BaseDocServing(TestCase):
    def setUp(self):
        # Re-initialize storage
        # Various tests override either this setting or various aspects of the storage engine
        # By resetting it every test case, we avoid this caching (which is a huge benefit in prod)
        serve.build_media_storage = storages["build-media"]

        self.eric = fixture.get(User, username="eric")
        self.eric.set_password("eric")
        self.eric.save()
        self.project = create_project(
            admin=self.eric,
            slug="project",
            privacy_level=PUBLIC,
            external_builds_privacy_level=PUBLIC,
            main_language_project=None,
        )
        self.project.versions.update(privacy_level=PUBLIC, built=True, active=True)
        self.version = self.project.versions.get(slug=LATEST)

        self.subproject = create_project(
            admin=self.eric,
            slug="subproject",
            main_language_project=None,
            privacy_level=PUBLIC,
            external_builds_privacy_level=PUBLIC,
        )
        self.subproject.versions.update(privacy_level=PUBLIC)
        self.project.add_subproject(self.subproject)
        self.translation = create_project(
            admin=self.eric,
            language="es",
            slug="translation",
            privacy_level=PUBLIC,
            external_builds_privacy_level=PUBLIC,
            main_language_project=self.project,
        )
        self.translation.versions.update(privacy_level=PUBLIC)

        self.subproject_translation = create_project(
            admin=self.eric,
            language="es",
            slug="subproject-translation",
            main_language_project=self.subproject,
            privacy_level=PUBLIC,
            external_builds_privacy_level=PUBLIC,
        )
        self.subproject_translation.versions.update(privacy_level=PUBLIC)

        self.subproject_alias = create_project(
            admin=self.eric,
            language="en",
            slug="subproject-alias",
            privacy_level=PUBLIC,
            external_builds_privacy_level=PUBLIC,
        )
        self.subproject_alias.versions.update(privacy_level=PUBLIC)
        self.project.add_subproject(self.subproject_alias, alias="this-is-an-alias")

        # These can be set to canonical as needed in specific tests
        self.domain = fixture.get(
            Domain,
            project=self.project,
            domain="docs1.example.com",
            https=True,
            ssl_status=SSL_STATUS_VALID,
        )
        self.domain2 = fixture.get(
            Domain,
            project=self.project,
            domain="docs2.example.com",
            https=True,
            ssl_status=SSL_STATUS_VALID,
        )
