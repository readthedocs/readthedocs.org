import django.db.models.deletion
from django.db import migrations
from django.db import models
from django_safemigrate import Safe


class Migration(migrations.Migration):
    safe = Safe.before_deploy()
    dependencies = [
        ("builds", "0080_version_ordering_ascending"),
    ]

    operations = [
        migrations.AddField(
            model_name="build",
            name="artifact_formats",
            field=models.JSONField(blank=True, null=True, verbose_name="Artifact formats"),
        ),
        migrations.AddField(
            model_name="version",
            name="build",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="builds.build",
                verbose_name="Build serving this version",
            ),
        ),
    ]
