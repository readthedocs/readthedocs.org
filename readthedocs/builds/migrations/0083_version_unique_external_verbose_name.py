from importlib import import_module

from django.db import migrations
from django.db import models
from django_safemigrate import Safe


merge_duplicates = import_module(
    "readthedocs.builds.migrations.0082_merge_duplicate_external_versions"
).merge_duplicates


def forwards_func(apps, schema_editor):
    """Merge duplicates created since the previous migration, blocking new ones."""
    is_postgres = schema_editor.connection.vendor == "postgresql"
    if is_postgres:
        schema_editor.execute("LOCK TABLE builds_version IN SHARE ROW EXCLUSIVE MODE")
    merge_duplicates(apps, schema_editor)
    if is_postgres:
        # Postgres can't create an index while foreign key checks are pending.
        schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")


class Migration(migrations.Migration):
    safe = Safe.before_deploy()

    dependencies = [
        ("builds", "0082_merge_duplicate_external_versions"),
    ]

    operations = [
        migrations.RunPython(forwards_func, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="version",
            constraint=models.UniqueConstraint(
                condition=models.Q(("type", "external")),
                fields=("project", "verbose_name"),
                name="builds_version_unique_external_verbose_name",
            ),
        ),
    ]
