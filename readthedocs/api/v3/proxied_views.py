from readthedocs.api.v3.views import BuildsViewSet
from readthedocs.core.mixins import ProxiedAPIMixin
from readthedocs.core.utils.extend import SettingsOverrideObject
from readthedocs.embed.v3.views import EmbedAPIBase
from readthedocs.proxito.cache import CDN_CACHE_CONTROL_HEADER
from readthedocs.proxito.cache import private_response
from readthedocs.proxito.views.hosting import BuildAddonsSerializer


class ProxiedEmbedAPIBase(ProxiedAPIMixin, EmbedAPIBase):
    pass


class ProxiedEmbedAPI(SettingsOverrideObject):
    _default_class = ProxiedEmbedAPIBase


class ProxiedBuildsViewSetBase(ProxiedAPIMixin, BuildsViewSet):
    """
    Builds of a version, listed from the domain its docs are served from.

    The addons poll this endpoint to tell readers when the page they have open
    was rebuilt, every few seconds while a build is running.

    Everyone reading a version asks for the same thing,
    so the response for a public version is cached at the CDN for a few seconds.
    However many tabs are polling, the application answers once per window.

    Builds are serialized as they are in the addons API response:
    El Proxito can't resolve the API URLs the ``_links`` field points to.
    """

    serializer_class = BuildAddonsSerializer

    # Seconds. Short enough that a finished build shows up promptly.
    cdn_cache_max_age = 15

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        version = self._get_parent_version()
        if version.is_public and version.project.is_public:
            response.headers[CDN_CACHE_CONTROL_HEADER] = f"public, max-age={self.cdn_cache_max_age}"
        else:
            private_response(response)
        return response


class ProxiedBuildsViewSet(SettingsOverrideObject):
    _default_class = ProxiedBuildsViewSetBase
