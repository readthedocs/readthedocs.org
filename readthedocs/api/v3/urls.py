from .routers import DefaultRouterWithNesting
from .views import AutomationRulesViewSet
from .views import BuildsCreateViewSet
from .views import BuildsViewSet
from .views import DomainsViewSet
from .views import EmailNotificationsViewSet
from .views import EnvironmentVariablesViewSet
from .views import IntegrationsViewSet
from .views import NotificationsBuildViewSet
from .views import NotificationsForUserViewSet
from .views import NotificationsOrganizationViewSet
from .views import NotificationsProjectViewSet
from .views import NotificationsUserViewSet
from .views import OrganizationsTeamsViewSet
from .views import OrganizationsViewSet
from .views import ProjectsViewSet
from .views import RedirectsViewSet
from .views import RemoteOrganizationViewSet
from .views import RemoteRepositoryViewSet
from .views import SubprojectRelationshipViewSet
from .views import TranslationRelationshipViewSet
from .views import UsersViewSet
from .views import VersionsViewSet
from .views import WebhooksViewSet


router = DefaultRouterWithNesting()

# allows /api/v3/projects/
# allows /api/v3/projects/pip/
# allows /api/v3/projects/pip/superproject/
# allows /api/v3/projects/pip/sync-versions/
# allows /api/v3/projects/pip/addons/
projects = router.register(
    r"projects",
    ProjectsViewSet,
    basename="projects",
)

# allows /api/v3/projects/pip/notifications/
projects.register(
    r"notifications",
    NotificationsProjectViewSet,
    basename="projects-notifications",
    parents_query_lookups=["project__slug"],
)

# allows /api/v3/projects/pip/subprojects/
subprojects = projects.register(
    r"subprojects",
    SubprojectRelationshipViewSet,
    basename="projects-subprojects",
    parents_query_lookups=["parent__slug"],
)

# allows /api/v3/projects/pip/translations/
translations = projects.register(
    r"translations",
    TranslationRelationshipViewSet,
    basename="projects-translations",
    parents_query_lookups=["main_language_project__slug"],
)

# allows /api/v3/projects/pip/versions/
# allows /api/v3/projects/pip/versions/latest/
versions = projects.register(
    r"versions",
    VersionsViewSet,
    basename="projects-versions",
    parents_query_lookups=["project__slug"],
)

# allows /api/v3/projects/pip/versions/v3.6.2/builds/
# allows /api/v3/projects/pip/versions/v3.6.2/builds/1053/
versions.register(
    r"builds",
    BuildsCreateViewSet,
    basename="projects-versions-builds",
    parents_query_lookups=[
        "project__slug",
        "version__slug",
    ],
)

# allows /api/v3/projects/pip/builds/
# allows /api/v3/projects/pip/builds/1053/
# allows /api/v3/projects/pip/builds/1053/cancel/
builds = projects.register(
    r"builds",
    BuildsViewSet,
    basename="projects-builds",
    parents_query_lookups=["project__slug"],
)

# allows /api/v3/projects/pip/builds/1053/notifications/
builds.register(
    r"notifications",
    NotificationsBuildViewSet,
    basename="projects-builds-notifications",
    parents_query_lookups=["project__slug", "build__id"],
)

# allows /api/v3/projects/pip/redirects/
# allows /api/v3/projects/pip/redirects/1053/
projects.register(
    r"redirects",
    RedirectsViewSet,
    basename="projects-redirects",
    parents_query_lookups=["project__slug"],
)

# allows /api/v3/projects/pip/environmentvariables/
# allows /api/v3/projects/pip/environmentvariables/1053/
projects.register(
    r"environmentvariables",
    EnvironmentVariablesViewSet,
    basename="projects-environmentvariables",
    parents_query_lookups=["project__slug"],
)

# allows /api/v3/projects/pip/domains/
# allows /api/v3/projects/pip/domains/1053/
projects.register(
    r"domains",
    DomainsViewSet,
    basename="projects-domains",
    parents_query_lookups=["project__slug"],
)

# allows /api/v3/projects/pip/email-notifications/
# allows /api/v3/projects/pip/email-notifications/1053/
projects.register(
    r"email-notifications",
    EmailNotificationsViewSet,
    basename="projects-email-notifications",
    parents_query_lookups=["project__slug"],
)

# allows /api/v3/projects/pip/webhooks/
# allows /api/v3/projects/pip/webhooks/1053/
projects.register(
    r"webhooks",
    WebhooksViewSet,
    basename="projects-webhooks",
    parents_query_lookups=["project__slug"],
)

# allows /api/v3/projects/pip/integrations/
# allows /api/v3/projects/pip/integrations/1053/
# allows /api/v3/projects/pip/integrations/1053/sync/
projects.register(
    r"integrations",
    IntegrationsViewSet,
    basename="projects-integrations",
    parents_query_lookups=["project__slug"],
)

# allows /api/v3/projects/pip/automation-rules/
# allows /api/v3/projects/pip/automation-rules/1053/
# allows /api/v3/projects/pip/automation-rules/1053/move/
projects.register(
    r"automation-rules",
    AutomationRulesViewSet,
    basename="projects-automation-rules",
    parents_query_lookups=["project__slug"],
)

# allows /api/v3/users/
users = router.register(
    r"users",
    UsersViewSet,
    basename="users",
)

# allows /api/v3/users/<username>/notifications/
users.register(
    r"notifications",
    NotificationsUserViewSet,
    basename="users-notifications",
    parents_query_lookups=["user__username"],
)

# allows /api/v3/organizations/
organizations = router.register(
    r"organizations",
    OrganizationsViewSet,
    basename="organizations",
)

# allows /api/v3/organizations/<slug>/notifications/
organizations.register(
    r"notifications",
    NotificationsOrganizationViewSet,
    basename="organizations-notifications",
    parents_query_lookups=["organization__slug"],
)

organizations.register(
    "teams",
    OrganizationsTeamsViewSet,
    basename="organizations-teams",
    parents_query_lookups=["organization__slug"],
)

# allows /api/v3/notifications/
router.register(
    r"notifications",
    NotificationsForUserViewSet,
    basename="notifications",
)

# allows /api/v3/remote/repositories/
router.register(
    r"remote/repositories",
    RemoteRepositoryViewSet,
    basename="remoterepositories",
)

# allows /api/v3/remote/organizations/
router.register(
    r"remote/organizations",
    RemoteOrganizationViewSet,
    basename="remoteorganizations",
)


urlpatterns = []
urlpatterns += router.urls
