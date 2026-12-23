from django.db import migrations
from django.db.models import Count
from django.db.models import Min
from django_safemigrate import Safe


def merge_duplicates(apps, schema_editor):
    """Keep the oldest external version for each pull request and move builds to it."""
    Version = apps.get_model("builds", "Version")
    Build = apps.get_model("builds", "Build")
    external = Version.objects.filter(type="external")
    duplicates = (
        external.values("project", "verbose_name")
        .annotate(count=Count("id"), keep=Min("id"))
        .filter(count__gt=1)
    )
    for result in duplicates:
        extra = external.filter(
            project=result["project"],
            verbose_name=result["verbose_name"],
        ).exclude(id=result["keep"])
        Build.objects.filter(version__in=extra).update(version_id=result["keep"])
        if extra.filter(state="closed").exists():
            external.filter(id=result["keep"]).update(state="closed")
        extra.delete()


class Migration(migrations.Migration):
    safe = Safe.before_deploy()

    dependencies = [
        ("builds", "0081_build_base_commit"),
    ]

    operations = [
        migrations.RunPython(merge_duplicates, migrations.RunPython.noop),
    ]
