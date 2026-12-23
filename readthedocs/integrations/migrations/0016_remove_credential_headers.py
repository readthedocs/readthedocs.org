from django.db import migrations
from django_safemigrate import Safe


# Request headers that are no longer stored with an exchange,
# see ``HttpExchangeManager.REQ_FILTER_RULES``.
CREDENTIAL_HEADERS = ["Authorization", "Proxy-Authorization", "Cookie"]


def forwards_func(apps, schema_editor):
    """Remove credentials from the request headers of already stored exchanges."""
    HttpExchange = apps.get_model("integrations", "HttpExchange")
    queryset = HttpExchange.objects.filter(
        request_headers__has_any_keys=CREDENTIAL_HEADERS,
    )
    for exchange in queryset.iterator():
        for header in CREDENTIAL_HEADERS:
            exchange.request_headers.pop(header, None)
        exchange.save(update_fields=["request_headers"])


class Migration(migrations.Migration):
    safe = Safe.after_deploy()

    dependencies = [
        ("integrations", "0015_add_github_app_integration"),
    ]

    operations = [
        migrations.RunPython(forwards_func, migrations.RunPython.noop),
    ]
