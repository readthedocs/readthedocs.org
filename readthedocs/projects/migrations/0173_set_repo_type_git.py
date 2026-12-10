from django.db import migrations
from django_safemigrate import Safe


def forward(apps, schema_editor):
    """
    Set all projects to Git.

    Git is the only supported repository type, and users can't change it,
    so projects moved from Mercurial, Subversion, or Bazaar to Git got stuck.
    """
    Project = apps.get_model("projects", "Project")
    Project.objects.exclude(repo_type="git").update(repo_type="git")


class Migration(migrations.Migration):
    safe = Safe.before_deploy()

    dependencies = [
        ("projects", "0172_update_docs_links_in_help_text"),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
