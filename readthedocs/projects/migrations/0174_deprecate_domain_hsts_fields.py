from django.db import migrations
from django.db import models
from django_safemigrate import Safe


class Migration(migrations.Migration):
    safe = Safe.before_deploy()

    dependencies = [
        ("projects", "0173_set_repo_type_git"),
    ]

    operations = [
        migrations.AlterField(
            model_name="httpheader",
            name="name",
            field=models.CharField(
                choices=[
                    ("access_control_allow_origin", "Access-Control-Allow-Origin"),
                    ("access_control_allow_headers", "Access-Control-Allow-Headers"),
                    ("access_control_expose_headers", "Access-Control-Expose-Headers"),
                    ("content_security_policy", "Content-Security-Policy"),
                    ("feature_policy", "Feature-Policy"),
                    ("permissions_policy", "Permissions-Policy"),
                    ("referrer_policy", "Referrer-Policy"),
                    ("x_frame_options", "X-Frame-Options"),
                    ("x_content_type_options", "X-Content-Type-Options"),
                    ("strict_transport_security", "Strict-Transport-Security"),
                ],
                max_length=128,
            ),
        ),
        migrations.AlterField(
            model_name="domain",
            name="hsts_max_age",
            field=models.PositiveIntegerField(
                blank=True,
                default=0,
                help_text="Set a custom max-age (eg. 31536000) for the HSTS header",
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name="domain",
            name="hsts_include_subdomains",
            field=models.BooleanField(
                blank=True,
                default=False,
                help_text="If hsts_max_age > 0, set the includeSubDomains flag with the HSTS header",
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name="domain",
            name="hsts_preload",
            field=models.BooleanField(
                blank=True,
                default=False,
                help_text="If hsts_max_age > 0, set the preload flag with the HSTS header",
                null=True,
            ),
        ),
    ]
