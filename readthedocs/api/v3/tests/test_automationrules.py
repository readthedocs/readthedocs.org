import django_dynamic_fixture as fixture
from django.urls import reverse

from readthedocs.builds.constants import ALL_VERSIONS
from readthedocs.builds.constants import BRANCH
from readthedocs.builds.constants import CUSTOM_MATCH
from readthedocs.builds.constants import SEMVER_VERSIONS
from readthedocs.builds.constants import TAG
from readthedocs.projects.models import AutomationRule

from .mixins import APIEndpointMixin


class AutomationRulesEndpointTests(APIEndpointMixin):
    def setUp(self):
        super().setUp()

        self.automation_rule = fixture.get(
            AutomationRule,
            id=1,
            created=self.created,
            modified=self.modified,
            project=self.project,
            priority=0,
            enabled=True,
            description="Activate tags",
            version_types=[TAG],
            version_predefined_match_pattern=SEMVER_VERSIONS,
            version_match_pattern=None,
            webhook_files_match_pattern=None,
            webhook_labels_match_pattern=None,
            webhook_commit_message_match_pattern=None,
            action=AutomationRule.ACTIVATE_VERSION_ACTION,
        )
        self.list_url = reverse(
            "projects-automation-rules-list",
            kwargs={"parent_lookup_project__slug": self.project.slug},
        )
        self.detail_url = reverse(
            "projects-automation-rules-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "automation_rule_pk": self.automation_rule.pk,
            },
        )

    def _auth(self, token=None):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {(token or self.token).key}")

    def test_unauthed(self):
        assert self.client.get(self.list_url).status_code == 401
        assert self.client.get(self.detail_url).status_code == 401
        assert self.client.post(self.list_url, {}).status_code == 401
        assert self.client.patch(self.detail_url, {}).status_code == 401
        assert self.client.delete(self.detail_url).status_code == 401

    def test_list(self):
        self._auth()
        response = self.client.get(self.list_url)
        assert response.status_code == 200
        assert response.json() == self._get_response_dict("projects-automation-rules-list")

    def test_detail(self):
        self._auth()
        response = self.client.get(self.detail_url)
        assert response.status_code == 200
        assert response.json() == self._get_response_dict("projects-automation-rules-detail")

    def test_others_project(self):
        others_rule = fixture.get(
            AutomationRule,
            project=self.others_project,
            version_types=[TAG],
            version_predefined_match_pattern=ALL_VERSIONS,
            action=AutomationRule.HIDE_VERSION_ACTION,
        )
        others_list_url = reverse(
            "projects-automation-rules-list",
            kwargs={"parent_lookup_project__slug": self.others_project.slug},
        )
        others_detail_url = reverse(
            "projects-automation-rules-detail",
            kwargs={
                "parent_lookup_project__slug": self.others_project.slug,
                "automation_rule_pk": others_rule.pk,
            },
        )
        data = {
            "version_types": [TAG],
            "version_predefined_match_pattern": ALL_VERSIONS,
            "action": AutomationRule.ACTIVATE_VERSION_ACTION,
        }

        self._auth()
        assert self.client.get(others_list_url).status_code == 403
        assert self.client.get(others_detail_url).status_code == 403
        assert self.client.post(others_list_url, data, format="json").status_code == 403
        assert self.client.patch(others_detail_url, {"enabled": False}).status_code == 403
        assert self.client.delete(others_detail_url).status_code == 403
        others_rule.refresh_from_db()
        assert others_rule.enabled
        assert self.others_project.automation_rules.count() == 1

        # A rule from another project can't be reached through my project.
        my_project_url = reverse(
            "projects-automation-rules-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "automation_rule_pk": others_rule.pk,
            },
        )
        assert self.client.get(my_project_url).status_code == 404

    def test_other_user(self):
        # A user who isn't a maintainer of the project can't manage its rules.
        self._auth(self.others_token)
        assert self.client.get(self.list_url).status_code == 403
        assert self.client.delete(self.detail_url).status_code == 403
        assert self.project.automation_rules.count() == 1

    def test_create(self):
        self._auth()
        response = self.client.post(
            self.list_url,
            {
                "description": "Build docs changes",
                "version_types": [BRANCH, TAG],
                "version_predefined_match_pattern": CUSTOM_MATCH,
                "version_match_pattern": "^release-.*$",
                "webhook_files_match_pattern": [" docs/*.md ", "", "requirements.txt"],
                "webhook_labels_match_pattern": "^docs$",
                "webhook_commit_message_match_pattern": "",
                "action": AutomationRule.TRIGGER_BUILD_ACTION,
            },
            format="json",
        )
        assert response.status_code == 201

        rule = AutomationRule.objects.get(pk=response.json()["pk"])
        assert rule.project == self.project
        assert rule.enabled
        assert rule.version_types == [BRANCH, TAG]
        assert rule.version_match_pattern == "^release-.*$"
        assert rule.webhook_files_match_pattern == ["docs/*.md", "requirements.txt"]
        assert rule.webhook_labels_match_pattern == "^docs$"
        assert rule.webhook_commit_message_match_pattern is None
        assert rule.action == AutomationRule.TRIGGER_BUILD_ACTION

        # New rules go first by default, like in the dashboard.
        self.automation_rule.refresh_from_db()
        assert rule.priority == 0
        assert self.automation_rule.priority == 1

        response_json = response.json()
        response_json["pk"] = 999
        response_json["created"] = "2019-04-29T10:00:00Z"
        response_json["modified"] = "2019-04-29T12:00:00Z"
        response_json["_links"]["_self"] = response_json["_links"]["_self"].replace(
            f"/{rule.pk}/", "/999/"
        )
        assert response_json == self._get_response_dict("projects-automation-rules-list_POST")

    def test_create_validation_errors(self):
        self._auth()

        response = self.client.post(self.list_url, {}, format="json")
        assert response.status_code == 400
        assert set(response.json()) == {
            "version_types",
            "version_predefined_match_pattern",
            "action",
        }

        valid = {
            "version_types": [TAG],
            "version_predefined_match_pattern": ALL_VERSIONS,
            "action": AutomationRule.ACTIVATE_VERSION_ACTION,
        }

        response = self.client.post(self.list_url, {**valid, "version_types": []}, format="json")
        assert response.status_code == 400
        assert response.json() == {
            "version_types": ["At least one version type must be selected."],
        }

        response = self.client.post(
            self.list_url, {**valid, "version_types": ["unknown"]}, format="json"
        )
        assert response.status_code == 400
        assert "version_types" in response.json()

        response = self.client.post(self.list_url, {**valid, "action": "invalid"}, format="json")
        assert response.status_code == 400
        assert "action" in response.json()

        response = self.client.post(
            self.list_url,
            {**valid, "version_predefined_match_pattern": CUSTOM_MATCH},
            format="json",
        )
        assert response.status_code == 400
        assert response.json() == {
            "version_match_pattern": [
                "You should use either a predefined match or a custom match."
            ],
        }

        for field in (
            "version_match_pattern",
            "webhook_labels_match_pattern",
            "webhook_commit_message_match_pattern",
        ):
            response = self.client.post(
                self.list_url,
                {**valid, "version_predefined_match_pattern": CUSTOM_MATCH, field: "*invalid"},
                format="json",
            )
            assert response.status_code == 400
            assert response.json()[field] == ["Invalid Python regular expression."]

        assert self.project.automation_rules.count() == 1

    def test_update(self):
        self._auth()

        response = self.client.patch(self.detail_url, {"enabled": False}, format="json")
        assert response.status_code == 200
        self.automation_rule.refresh_from_db()
        assert not self.automation_rule.enabled

        # Switching to a custom match requires a pattern, also on partial updates.
        response = self.client.patch(
            self.detail_url,
            {"version_predefined_match_pattern": CUSTOM_MATCH},
            format="json",
        )
        assert response.status_code == 400

        response = self.client.put(
            self.detail_url,
            {
                "version_types": [BRANCH],
                "version_predefined_match_pattern": CUSTOM_MATCH,
                "version_match_pattern": "^main$",
                "action": AutomationRule.HIDE_VERSION_ACTION,
            },
            format="json",
        )
        assert response.status_code == 200
        self.automation_rule.refresh_from_db()
        assert self.automation_rule.version_types == [BRANCH]
        assert self.automation_rule.version_predefined_match_pattern == CUSTOM_MATCH
        assert self.automation_rule.version_match_pattern == "^main$"
        assert self.automation_rule.action == AutomationRule.HIDE_VERSION_ACTION

    def test_priority(self):
        self._auth()
        data = {
            "version_types": [TAG],
            "version_predefined_match_pattern": ALL_VERSIONS,
            "action": AutomationRule.ACTIVATE_VERSION_ACTION,
        }

        # Explicitly create a rule at the end; out of range values are clamped.
        response = self.client.post(self.list_url, {**data, "priority": 10}, format="json")
        assert response.status_code == 201
        last_rule = AutomationRule.objects.get(pk=response.json()["pk"])
        assert last_rule.priority == 1

        response = self.client.post(self.list_url, {**data, "priority": 1}, format="json")
        assert response.status_code == 201
        middle_rule = AutomationRule.objects.get(pk=response.json()["pk"])

        self.automation_rule.refresh_from_db()
        last_rule.refresh_from_db()
        assert self.automation_rule.priority == 0
        assert middle_rule.priority == 1
        assert last_rule.priority == 2

        # Move the first rule to the end.
        response = self.client.patch(self.detail_url, {"priority": 2}, format="json")
        assert response.status_code == 200
        self.automation_rule.refresh_from_db()
        middle_rule.refresh_from_db()
        last_rule.refresh_from_db()
        assert middle_rule.priority == 0
        assert last_rule.priority == 1
        assert self.automation_rule.priority == 2

        response = self.client.post(self.list_url, {**data, "priority": -1}, format="json")
        assert response.status_code == 400
        assert "priority" in response.json()

        # Deleting a rule moves the ones below it up.
        response = self.client.delete(
            reverse(
                "projects-automation-rules-detail",
                kwargs={
                    "parent_lookup_project__slug": self.project.slug,
                    "automation_rule_pk": middle_rule.pk,
                },
            )
        )
        assert response.status_code == 204
        self.automation_rule.refresh_from_db()
        last_rule.refresh_from_db()
        assert last_rule.priority == 0
        assert self.automation_rule.priority == 1

    def test_delete(self):
        self._auth()
        response = self.client.delete(self.detail_url)
        assert response.status_code == 204
        assert self.project.automation_rules.count() == 0
