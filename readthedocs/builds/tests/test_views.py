from unittest import mock

from django.conf import settings
from django.contrib.auth.models import AnonymousUser, User
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django_dynamic_fixture import get

from readthedocs.builds.constants import (
    BUILD_STATE_CANCELLED,
    BUILD_STATE_INSTALLING,
    BUILD_STATE_TRIGGERED,
)
from readthedocs.builds.models import Build, Version
from readthedocs.builds.views import BuildDetail
from readthedocs.organizations.models import Organization
from readthedocs.projects.constants import PRIVATE, PUBLIC
from readthedocs.projects.models import Project


@mock.patch("readthedocs.core.utils.app")
class CancelBuildViewTests(TestCase):
    def setUp(self):
        self.user = get(User, username="test")
        self.project = self._get_project(owners=[self.user], privacy_level=PUBLIC)
        self.version = get(Version, project=self.project, privacy_level=PUBLIC)
        self.build = get(
            Build,
            project=self.project,
            version=self.version,
            task_id="1234",
            state=BUILD_STATE_INSTALLING,
        )

    def test_cancel_running_build(self, app):
        self.build.state = BUILD_STATE_INSTALLING
        self.build.save()
        self.client.force_login(self.user)
        url = reverse("builds_detail", args=[self.project.slug, self.build.pk])
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 302)
        app.control.revoke.assert_called_once_with(
            self.build.task_id, signal=mock.ANY, terminate=True
        )
        self.build.refresh_from_db()
        self.assertEqual(self.build.state, BUILD_STATE_INSTALLING)

    def test_cancel_triggered_build(self, app):
        self.build.state = BUILD_STATE_TRIGGERED
        self.build.save()
        self.client.force_login(self.user)
        url = reverse("builds_detail", args=[self.project.slug, self.build.pk])
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 302)
        app.control.revoke.assert_called_once_with(
            self.build.task_id, signal=mock.ANY, terminate=True
        )
        self.build.refresh_from_db()
        self.assertEqual(self.build.state, BUILD_STATE_CANCELLED)

    def test_cancel_triggered_build_not_dispatched(self, app):
        """A build no worker was handed yet has no task to revoke."""
        self.build.state = BUILD_STATE_TRIGGERED
        self.build.task_id = None
        self.build.save()
        self.client.force_login(self.user)
        url = reverse("builds_detail", args=[self.project.slug, self.build.pk])
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 302)
        app.control.revoke.assert_not_called()
        self.build.refresh_from_db()
        self.assertEqual(self.build.state, BUILD_STATE_CANCELLED)
        self.assertEqual(self.build.success, False)

    def test_cancel_build_anonymous_user(self, app):
        url = reverse("builds_detail", args=[self.project.slug, self.build.pk])
        self.client.logout()
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 302)
        app.control.revoke.assert_not_called()

    def test_cancel_build_from_another_project(self, app):
        another_user = get(User)
        another_project = self._get_project(owners=[another_user], privacy_level=PUBLIC)
        another_project.versions.update(privacy_level=PUBLIC)
        another_build = get(
            Build,
            project=another_project,
            version=another_project.versions.first(),
            state=BUILD_STATE_INSTALLING,
            task_id="5678",
        )

        self.client.force_login(another_user)

        url = reverse("builds_detail", args=[self.project.slug, self.build.pk])
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 403)
        app.control.revoke.assert_not_called()

        url = reverse("builds_detail", args=[another_project.slug, self.build.pk])
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 404)
        app.control.revoke.assert_not_called()

        url = reverse("builds_detail", args=[another_project.slug, another_build.pk])
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 302)
        app.control.revoke.assert_called_once_with(
            another_build.task_id, signal=mock.ANY, terminate=True
        )

    def _get_project(self, owners, **kwargs):
        # TODO: don't set `users=owners` when using orgs, it's redundant.
        project = get(Project, users=owners, **kwargs)
        get(Organization, projects=[project], owners=owners)
        return project


@override_settings(RTD_ALLOW_ORGANIZATIONS=True)
class CancelBuildViewWithOrganizationsTests(CancelBuildViewTests):
    pass


class BuildViewsTests(TestCase):
    def setUp(self):
        self.user = get(User, username="test")
        self.project = get(Project, users=[self.user], privacy_level=PUBLIC)
        self.version = get(Version, project=self.project, privacy_level=PUBLIC)
        self.build = get(
            Build,
            project=self.project,
            version=self.version,
            task_id="1234",
            state=BUILD_STATE_INSTALLING,
        )

    @mock.patch(
        "readthedocs.builds.views.BuildList.is_show_dashboard_denied_wrapper",
        mock.MagicMock(return_value=True),
    )
    def test_builds_list_view_spam_project(self):
        url = reverse("builds_project_list", args=[self.project.slug])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 410)

    @mock.patch(
        "readthedocs.builds.views.BuildDetail.is_show_dashboard_denied_wrapper",
        mock.MagicMock(return_value=True),
    )
    def test_builds_detail_view_spam_project(self):
        url = reverse("builds_detail", args=[self.project.slug, self.build.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 410)

    def test_builds_detail_view_loads_the_build_once(self):
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        view = BuildDetail()
        view.setup(request, project_slug=self.project.slug, build_pk=self.build.pk)
        build = view.get_object()
        with self.assertNumQueries(0):
            assert view.get_object() == build

    @mock.patch("readthedocs.builds.views.BuildList.max_builds_anonymous", 2)
    def test_builds_list_view_is_limited_for_anonymous_users(self):
        url = reverse("builds_project_list", args=[self.project.slug])
        old_version = get(Version, project=self.project, privacy_level=PUBLIC, active=True)
        private_version = get(Version, project=self.project, privacy_level=PRIVATE, active=True)

        self.build.version = old_version
        self.build.save()
        response = self.client.get(url)
        assert list(response.context["build_qs"]) == [self.build]
        assert "max_builds" not in response.context

        build = get(Build, project=self.project, version=self.version)
        private_build = get(Build, project=self.project, version=private_version)

        # The private build counts towards the limit, but it isn't listed.
        response = self.client.get(url)
        assert list(response.context["build_qs"]) == [build]
        assert response.context["max_builds"] == 2

        # Filters only search the most recent builds.
        response = self.client.get(url, {"version__slug": old_version.slug})
        assert list(response.context["build_qs"]) == []
        assert response.context["max_builds"] == 2

        # Older builds still have a detail page.
        detail_url = reverse("builds_detail", args=[self.project.slug, self.build.pk])
        assert self.client.get(detail_url).status_code == 200

        self.client.force_login(get(User))
        response = self.client.get(url)
        assert list(response.context["build_qs"]) == [build, self.build]
        assert "max_builds" not in response.context

        self.client.force_login(self.user)
        response = self.client.get(url)
        assert list(response.context["build_qs"]) == [private_build, build, self.build]
