from django.db import migrations
from django.db import models
from django_safemigrate import Safe


class Migration(migrations.Migration):
    safe = Safe.before_deploy()

    dependencies = [
        ("projects", "0172_update_docs_links_in_help_text"),
    ]

    operations = [
        migrations.AddField(
            model_name="historicalproject",
            name="setup_checklist_dismissed",
            field=models.BooleanField(
                db_default=False,
                default=False,
                help_text="Hide the setup checklist on the settings overview.",
                verbose_name="Setup checklist dismissed",
            ),
        ),
        migrations.AddField(
            model_name="project",
            name="setup_checklist_dismissed",
            field=models.BooleanField(
                db_default=False,
                default=False,
                help_text="Hide the setup checklist on the settings overview.",
                verbose_name="Setup checklist dismissed",
            ),
        ),
    ]
