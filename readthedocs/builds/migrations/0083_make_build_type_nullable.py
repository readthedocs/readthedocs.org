from django.db import migrations
from django.db import models
from django_safemigrate import Safe


class Migration(migrations.Migration):
    safe = Safe.before_deploy()

    dependencies = [
        ("builds", "0082_remove_redundant_indexes"),
    ]

    operations = [
        migrations.AlterField(
            model_name="build",
            name="type",
            field=models.CharField(
                blank=True,
                choices=[
                    ("html", "HTML"),
                    ("pdf", "PDF"),
                    ("epub", "Epub"),
                    ("man", "Manpage"),
                    ("dash", "Dash"),
                ],
                default="html",
                max_length=55,
                null=True,
                verbose_name="Type",
            ),
        ),
    ]
