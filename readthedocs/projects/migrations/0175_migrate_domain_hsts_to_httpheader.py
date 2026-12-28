from django.db import migrations
from django.db.models import Q
from django_safemigrate import Safe


def forward(apps, schema_editor):
    """
    Copy the HSTS settings from ``Domain`` into ``HTTPHeader``.

    This must run before the deploy,
    since the new code doesn't read the settings from ``Domain``.
    """
    Domain = apps.get_model("projects", "Domain")
    HTTPHeader = apps.get_model("projects", "HTTPHeader")

    # Names aren't enforced by the database,
    # so the header could have been created with its real name too.
    domains_with_header = HTTPHeader.objects.filter(
        Q(name__iexact="strict_transport_security") | Q(name__iexact="Strict-Transport-Security")
    ).values("domain_id")

    domains = Domain.objects.filter(hsts_max_age__gt=0).exclude(pk__in=domains_with_header)
    # Evaluate the queryset first, as we are changing the table used to filter it.
    for domain in list(domains):
        values = [f"max-age={domain.hsts_max_age}"]
        if domain.hsts_include_subdomains:
            values.append("includeSubDomains")
        if domain.hsts_preload:
            values.append("preload")

        HTTPHeader.objects.create(
            domain=domain,
            name="strict_transport_security",
            value="; ".join(values),
            only_if_secure_request=True,
        )


class Migration(migrations.Migration):
    safe = Safe.before_deploy()

    dependencies = [
        ("projects", "0174_deprecate_domain_hsts_fields"),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
