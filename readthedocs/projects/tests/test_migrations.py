import importlib

from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.test import TestCase
from django.test import override_settings
from django_dynamic_fixture import get

from readthedocs.projects.models import Domain
from readthedocs.projects.models import HTTPHeader
from readthedocs.projects.models import Project


class DomainHSTSMigrationTest(TestCase):
    HSTS_FIELDS = ("hsts_max_age", "hsts_include_subdomains", "hsts_preload")

    def setUp(self):
        self.migration = importlib.import_module(
            "readthedocs.projects.migrations.0175_migrate_domain_hsts_to_httpheader"
        )
        # Tests run with ``--nomigrations``, restore the default to load the real migrations.
        with override_settings(MIGRATION_MODULES={}):
            loader = MigrationLoader(None)
        self.apps = loader.project_state(("projects", "0174_deprecate_domain_hsts_fields")).apps

        # The test database is created from the current models,
        # so the columns the migration reads need to be added back.
        # This is reverted with the transaction of the test.
        OldDomain = self.apps.get_model("projects", "Domain")
        with connection.cursor() as cursor:
            columns = {
                column.name
                for column in connection.introspection.get_table_description(
                    cursor, OldDomain._meta.db_table
                )
            }
            for name in self.HSTS_FIELDS:
                if name in columns:
                    continue
                field = OldDomain._meta.get_field(name)
                table = connection.ops.quote_name(OldDomain._meta.db_table)
                column = connection.ops.quote_name(field.column)
                cursor.execute(
                    f"ALTER TABLE {table} ADD COLUMN {column} {field.db_type(connection)} NULL"
                )

        self.project = get(Project)

    def _domain(self, name, max_age, include_subdomains=False, preload=False):
        domain = get(Domain, project=self.project, domain=name)
        self.apps.get_model("projects", "Domain").objects.filter(pk=domain.pk).update(
            hsts_max_age=max_age,
            hsts_include_subdomains=include_subdomains,
            hsts_preload=preload,
        )
        return domain

    def _headers(self, domain):
        return list(domain.http_headers.values_list("name", "value", "only_if_secure_request"))

    def test_copy_hsts_settings(self):
        name = "strict_transport_security"
        cases = [
            (self._domain("a.example.com", 3600), "max-age=3600"),
            (
                self._domain("b.example.com", 3600, include_subdomains=True),
                "max-age=3600; includeSubDomains",
            ),
            (self._domain("c.example.com", 3600, preload=True), "max-age=3600; preload"),
            (
                self._domain("d.example.com", 31536000, include_subdomains=True, preload=True),
                "max-age=31536000; includeSubDomains; preload",
            ),
        ]
        disabled = self._domain("e.example.com", 0, include_subdomains=True, preload=True)
        null = self._domain("f.example.com", None, include_subdomains=None, preload=None)

        # Running it twice doesn't create duplicates.
        for _ in range(2):
            self.migration.forward(self.apps, None)
            for domain, value in cases:
                assert self._headers(domain) == [(name, value, True)]
            assert self._headers(disabled) == []
            assert self._headers(null) == []

    def test_existing_header_is_kept(self):
        for i, name in enumerate(["strict_transport_security", "Strict-Transport-Security"]):
            domain = self._domain(f"{i}.example.com", 3600)
            get(
                HTTPHeader,
                domain=domain,
                name=name,
                value="max-age=60",
                only_if_secure_request=True,
            )
            self.migration.forward(self.apps, None)
            assert self._headers(domain) == [(name, "max-age=60", True)]

    def test_other_headers_are_kept(self):
        domain = self._domain("docs.example.com", 3600)
        get(
            HTTPHeader,
            domain=domain,
            name="x_frame_options",
            value="DENY",
            only_if_secure_request=False,
        )
        self.migration.forward(self.apps, None)
        assert sorted(self._headers(domain)) == [
            ("strict_transport_security", "max-age=3600", True),
            ("x_frame_options", "DENY", False),
        ]
