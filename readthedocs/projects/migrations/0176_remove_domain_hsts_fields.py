from django.db import migrations
from django_safemigrate import Safe


class Migration(migrations.Migration):
    safe = Safe.after_deploy()

    dependencies = [
        ("projects", "0175_migrate_domain_hsts_to_httpheader"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="domain",
            name="hsts_include_subdomains",
        ),
        migrations.RemoveField(
            model_name="domain",
            name="hsts_max_age",
        ),
        migrations.RemoveField(
            model_name="domain",
            name="hsts_preload",
        ),
    ]
