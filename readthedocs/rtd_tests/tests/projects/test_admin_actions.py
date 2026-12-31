from unittest import mock

import django_dynamic_fixture as fixture
from django import urls
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.auth.models import User
from django.test import TestCase

from readthedocs.projects.models import Project


class ProjectAdminActionsTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = fixture.get(User)
        cls.admin = fixture.get(User, is_staff=True, is_superuser=True)
        cls.project = fixture.get(
            Project,
            main_language_project=None,
            users=[cls.owner],
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def test_project_ban_owner(self):
        self.assertFalse(self.owner.profile.banned)
        action_data = {
            ACTION_CHECKBOX_NAME: [self.project.pk],
            "action": "ban_owner",
            "index": 0,
        }
        resp = self.client.post(
            urls.reverse("admin:projects_project_changelist"),
            action_data,
        )
        self.assertTrue(self.project.users.filter(profile__banned=True).exists())
        self.assertFalse(self.project.users.filter(profile__banned=False).exists())

    def test_project_ban_multiple_owners(self):
        owner_b = fixture.get(User)
        self.project.users.add(owner_b)
        self.assertFalse(self.owner.profile.banned)
        self.assertFalse(owner_b.profile.banned)
        action_data = {
            ACTION_CHECKBOX_NAME: [self.project.pk],
            "action": "ban_owner",
            "index": 0,
        }
        resp = self.client.post(
            urls.reverse("admin:projects_project_changelist"),
            action_data,
        )
        self.assertFalse(self.project.users.filter(profile__banned=True).exists())
        self.assertEqual(self.project.users.filter(profile__banned=False).count(), 2)

    def test_filter_owner_not_banned(self):
        banned_owner = fixture.get(User)
        banned_owner.profile.banned = True
        banned_owner.profile.save()
        banned_project = fixture.get(
            Project,
            main_language_project=None,
            users=[banned_owner, fixture.get(User)],
        )
        resp = self.client.get(
            urls.reverse("admin:projects_project_changelist"),
            {"project_owner_banned": "false"},
        )
        assert list(resp.context["cl"].queryset) == [self.project]

    def test_filter_owner_banned(self):
        banned_owner = fixture.get(User)
        banned_owner.profile.banned = True
        banned_owner.profile.save()
        banned_project = fixture.get(
            Project,
            main_language_project=None,
            users=[banned_owner, fixture.get(User)],
        )
        resp = self.client.get(
            urls.reverse("admin:projects_project_changelist"),
            {"project_owner_banned": "true"},
        )
        assert list(resp.context["cl"].queryset) == [banned_project]

    def test_project_mark_as_not_spam(self):
        spam_project = fixture.get(Project, is_spam=True)
        action_data = {
            ACTION_CHECKBOX_NAME: [self.project.pk, spam_project.pk],
            "action": "mark_as_not_spam",
            "index": 0,
        }
        self.client.post(
            urls.reverse("admin:projects_project_changelist"),
            action_data,
        )
        self.project.refresh_from_db()
        spam_project.refresh_from_db()
        assert self.project.is_spam is False
        assert spam_project.is_spam is False

    @mock.patch("readthedocs.projects.admin.clean_project_resources")
    def test_project_delete(self, clean_project_resources):
        """Test project and artifacts are removed."""
        action_data = {
            ACTION_CHECKBOX_NAME: [self.project.pk],
            "action": "delete_selected",
            "index": 0,
            "post": "yes",
        }
        resp = self.client.post(
            urls.reverse("admin:projects_project_changelist"),
            action_data,
        )
        self.assertFalse(Project.objects.filter(pk=self.project.pk).exists())
        clean_project_resources.assert_has_calls(
            [
                mock.call(
                    self.project,
                ),
            ]
        )
