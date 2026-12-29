from django.db import migrations
from django_safemigrate import Safe


class Migration(migrations.Migration):
    safe = Safe.after_deploy()

    dependencies = [
        ("builds", "0083_make_build_type_nullable"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="build",
            name="type",
        ),
    ]
