import json
from contextlib import contextmanager
from unittest import mock

from django.test import TestCase
from django_dynamic_fixture import get

from readthedocs.builds.constants import BUILD_STATE_FINISHED, EXTERNAL, LATEST
from readthedocs.builds.models import Build, Version
from readthedocs.filetreediff import get_base_version, get_diff, snapshot_base_manifest
from readthedocs.filetreediff.dataclasses import HASHER_VERSION, FileTreeDiffManifest
from readthedocs.projects.models import Project
from readthedocs.rtd_tests.storage import BuildMediaFileSystemStorageTest


def _mock_open(content):
    @contextmanager
    def f(*args, **kwargs):
        read_mock = mock.MagicMock()
        read_mock.read.return_value = content
        yield read_mock

    return f


def _mock_manifest(
    build_id: int,
    files: dict[str, str],
    text_hashes: dict[str, str] | None = None,
    hasher_version: int | None = None,
):
    """
    Mock the manifest file of a version.

    ``files`` maps each path to the hash of its HTML, ``text_hashes`` to the
    hash of its content, defaulting to the same hash. Manifests written before
    the content hash was introduced don't have it, pass an empty dict for those.
    Manifests written before ``hasher_version`` don't have that key either,
    which is the default here.
    """
    if text_hashes is None:
        text_hashes = files
    manifest_files = {}
    for path, main_content_hash in files.items():
        manifest_files[path] = {"main_content_hash": main_content_hash}
        if path in text_hashes:
            manifest_files[path]["text_hash"] = text_hashes[path]
    manifest = {"build": {"id": build_id}, "files": manifest_files}
    if hasher_version is not None:
        manifest["hasher_version"] = hasher_version
    return _mock_open(json.dumps(manifest))


# We are overriding the storage class instead of using RTD_BUILD_MEDIA_STORAGE,
# since the setting is evaluated just once (first test to use the storage
# backend will set it for the whole test suite).
@mock.patch(
    "readthedocs.filetreediff.build_media_storage",
    new=BuildMediaFileSystemStorageTest(),
)
class TestsFileTreeDiff(TestCase):
    def setUp(self):
        self.project = get(Project)
        self.version_a = self.project.versions.get(slug=LATEST)
        self.build_a_old = get(
            Build,
            project=self.project,
            version=self.version_a,
            state=BUILD_STATE_FINISHED,
            success=True,
        )
        self.build_a = get(
            Build,
            project=self.project,
            version=self.version_a,
            state=BUILD_STATE_FINISHED,
            success=True,
        )
        self.version_b = get(
            Version,
            project=self.project,
            slug="v2",
            active=True,
            built=True,
        )
        self.build_b_old = get(
            Build,
            project=self.project,
            version=self.version_b,
            state=BUILD_STATE_FINISHED,
            success=True,
        )
        self.build_b = get(
            Build,
            project=self.project,
            version=self.version_b,
            state=BUILD_STATE_FINISHED,
            success=True,
        )

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_diff_no_changes(self, storage_open):
        files_a = {
            "index.html": "hash1",
            "tutorials/index.html": "hash2",
        }
        storage_open.side_effect = [
            _mock_manifest(self.build_a.id, files_a)(),
            _mock_manifest(self.build_b.id, files_a)(),
        ]
        diff = get_diff(self.version_a, self.version_b)
        assert diff.added == []
        assert diff.deleted == []
        assert diff.modified == []
        assert diff.summary == ""
        assert diff.single_status is None
        assert not diff.outdated

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_diff_changes(self, storage_open):
        files_a = {
            "index.html": "hash1",
            "tutorials/index.html": "hash2",
            "new-file.html": "hash-new",
        }
        files_b = {
            "index.html": "hash1",
            "tutorials/index.html": "hash-changed",
            "deleted.html": "hash-deleted",
        }
        storage_open.side_effect = [
            _mock_manifest(self.build_a.id, files_a)(),
            _mock_manifest(self.build_b.id, files_b)(),
        ]
        diff = get_diff(self.version_a, self.version_b)
        assert [file.path for file in diff.files] == ["deleted.html", "new-file.html", "tutorials/index.html"]
        assert [file.path for file in diff.added] == ["new-file.html"]
        assert [file.path for file in diff.deleted] == ["deleted.html"]
        assert [file.path for file in diff.modified] == ["tutorials/index.html"]
        assert diff.summary == "1 added · 1 modified · 1 deleted"
        assert diff.single_status is None
        assert not diff.outdated

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_diff_summary_omits_empty_categories(self, storage_open):
        files_a = {"index.html": "hash1", "new-file.html": "hash-new"}
        files_b = {"index.html": "hash1"}
        storage_open.side_effect = [
            _mock_manifest(self.build_a.id, files_a)(),
            _mock_manifest(self.build_b.id, files_b)(),
        ]
        diff = get_diff(self.version_a, self.version_b)
        assert diff.summary == "1 added"
        assert diff.single_status == "added"

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_redirect_from_url_is_the_path_readers_request(self, storage_open):
        """MkDocs and dirhtml write ``foo/index.html``; readers ask for ``/foo/``."""
        files_a = {}
        files_b = {"about.html": "h1", "index.html": "h2", "guides/index.html": "h3"}
        storage_open.side_effect = [
            _mock_manifest(self.build_a.id, files_a)(),
            _mock_manifest(self.build_b.id, files_b)(),
        ]
        diff = get_diff(self.version_a, self.version_b)
        assert [file.redirect_from_url for file in diff.deleted] == ["/about.html", "/", "/guides/"]

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_diff_manifests_without_content_hashes(self, storage_open):
        """Manifests written before the content hash compare by their HTML hash."""
        storage_open.side_effect = [
            _mock_manifest(self.build_a.id, {"index.html": "hash-changed"}, text_hashes={})(),
            _mock_manifest(self.build_b.id, {"index.html": "hash1"}, text_hashes={})(),
        ]
        diff = get_diff(self.version_a, self.version_b)
        assert [file.path for file in diff.modified] == ["index.html"]

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_diff_one_manifest_without_content_hashes(self, storage_open):
        """When one side has no content hash, both sides compare by their HTML hash."""
        storage_open.side_effect = [
            _mock_manifest(self.build_a.id, {"index.html": "html1"}, {"index.html": "content1"})(),
            _mock_manifest(self.build_b.id, {"index.html": "html1"}, text_hashes={})(),
        ]
        diff = get_diff(self.version_a, self.version_b)
        assert diff.modified == []

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_diff_prefers_content_hashes(self, storage_open):
        """A page whose HTML changed but whose content didn't isn't modified."""
        text_hashes = {"index.html": "same-content"}
        storage_open.side_effect = [
            _mock_manifest(self.build_a.id, {"index.html": "html1"}, text_hashes)(),
            _mock_manifest(self.build_b.id, {"index.html": "html2"}, text_hashes)(),
        ]
        diff = get_diff(self.version_a, self.version_b)
        assert diff.modified == []

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_missing_manifest(self, storage_open):
        storage_open.side_effect = FileNotFoundError
        diff = get_diff(self.version_a, self.version_b)
        assert diff is None

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_base_version_not_active(self, storage_open):
        self.version_b.active = False
        self.version_b.save()
        diff = get_diff(self.version_a, self.version_b)
        assert diff is None
        storage_open.assert_not_called()

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_base_version_not_built(self, storage_open):
        self.version_b.built = False
        self.version_b.save()
        diff = get_diff(self.version_a, self.version_b)
        assert diff is None
        storage_open.assert_not_called()

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_outdated_diff(self, storage_open):
        files_a = {
            "index.html": "hash1",
            "tutorials/index.html": "hash2",
            "new-file.html": "hash-new",
        }
        files_b = {
            "index.html": "hash1",
            "tutorials/index.html": "hash-changed",
            "deleted.html": "hash-deleted",
        }
        storage_open.side_effect = [
            _mock_manifest(self.build_a_old.id, files_a)(),
            _mock_manifest(self.build_b_old.id, files_b)(),
        ]
        diff = get_diff(self.version_a, self.version_b)
        assert [file.path for file in diff.files] == ["deleted.html", "new-file.html", "tutorials/index.html"]
        assert [file.path for file in diff.added] == ["new-file.html"]
        assert [file.path for file in diff.deleted] == ["deleted.html"]
        assert [file.path for file in diff.modified] == ["tutorials/index.html"]
        assert diff.outdated

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_diff_hasher_version_mismatch(self, storage_open):
        """Hashes from different hasher versions aren't comparable."""
        files_a = {
            "index.html": "hash1",
        }
        storage_open.side_effect = [
            _mock_manifest(self.build_a.id, files_a, hasher_version=HASHER_VERSION + 1)(),
            _mock_manifest(self.build_b.id, files_a)(),
        ]
        diff = get_diff(self.version_a, self.version_b)
        assert diff.outdated

    def test_manifest_hasher_version_round_trip(self):
        manifest = FileTreeDiffManifest(build_id=1, files=[])
        assert manifest.hasher_version == HASHER_VERSION

        data = manifest.as_dict()
        assert data["hasher_version"] == HASHER_VERSION
        assert FileTreeDiffManifest.from_dict(data).hasher_version == HASHER_VERSION

        # Manifests written before the field existed default to version 1.
        del data["hasher_version"]
        assert FileTreeDiffManifest.from_dict(data).hasher_version == 1


@mock.patch(
    "readthedocs.filetreediff.build_media_storage",
    new=BuildMediaFileSystemStorageTest(),
)
class TestsBaseManifestSnapshot(TestCase):
    """Tests for base manifest snapshotting (stale branch fix)."""

    def setUp(self):
        self.project = get(Project)
        self.base_version = self.project.versions.get(slug=LATEST)
        self.base_version.active = True
        self.base_version.built = True
        self.base_version.save()
        self.base_build = get(
            Build,
            project=self.project,
            version=self.base_version,
            state=BUILD_STATE_FINISHED,
            success=True,
        )
        self.pr_version = get(
            Version,
            project=self.project,
            slug="pr-42",
            verbose_name="42",
            type=EXTERNAL,
            active=True,
            built=True,
        )
        self.pr_build = get(
            Build,
            project=self.project,
            version=self.pr_version,
            state=BUILD_STATE_FINISHED,
            success=True,
        )

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_snapshot_used_over_live_base(self, storage_open):
        """For PRs, get_diff uses the snapshot instead of the live base manifest."""
        pr_files = {"index.html": "pr-hash", "new-page.html": "new-hash"}
        snapshot_files = {"index.html": "original-hash"}

        # get_diff reads: 1) PR manifest, 2) base snapshot
        storage_open.side_effect = [
            _mock_manifest(self.pr_build.id, pr_files)(),
            _mock_manifest(self.base_build.id, snapshot_files)(),
        ]
        diff = get_diff(self.pr_version, self.base_version)
        assert [f.path for f in diff.added] == ["new-page.html"]
        assert [f.path for f in diff.modified] == ["index.html"]
        assert diff.deleted == []

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_fallback_to_live_base_when_no_snapshot(self, storage_open):
        pr_files = {"index.html": "pr-hash"}
        live_base_files = {"index.html": "live-hash"}

        # 1) PR manifest, 2) snapshot miss, 3) live base manifest
        storage_open.side_effect = [
            _mock_manifest(self.pr_build.id, pr_files)(),
            FileNotFoundError,
            _mock_manifest(self.base_build.id, live_base_files)(),
        ]
        diff = get_diff(self.pr_version, self.base_version)
        assert [f.path for f in diff.modified] == ["index.html"]

    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_snapshot_prevents_false_positives_from_stale_base(self, storage_open):
        """
        PR only changed index.html. Meanwhile base added extra.html.
        Without snapshot the diff would show extra.html as deleted — bogus.
        """
        pr_files = {"index.html": "pr-hash", "about.html": "same-hash"}
        snapshot_files = {"index.html": "original-hash", "about.html": "same-hash"}

        storage_open.side_effect = [
            _mock_manifest(self.pr_build.id, pr_files)(),
            _mock_manifest(self.base_build.id, snapshot_files)(),
        ]
        diff = get_diff(self.pr_version, self.base_version)
        assert [f.path for f in diff.modified] == ["index.html"]
        assert diff.added == []
        assert diff.deleted == []

    @mock.patch.object(BuildMediaFileSystemStorageTest, "exists", return_value=True)
    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_snapshot_is_write_once(self, storage_open, storage_exists):
        """snapshot_base_manifest is a no-op if a snapshot already exists."""
        snapshot_base_manifest(self.pr_version, self.base_version)
        storage_open.assert_not_called()

    @mock.patch.object(BuildMediaFileSystemStorageTest, "exists", return_value=True)
    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_snapshot_is_refreshed_when_the_pr_contains_the_base_manifest_commit(
        self, storage_open, storage_exists
    ):
        self.base_build.commit = "base123"
        self.base_build.save()
        storage_open.side_effect = [
            _mock_manifest(self.base_build.id, {"index.html": "fresh-hash"})(),
            mock.MagicMock(),
        ]
        snapshot_base_manifest(self.pr_version, self.base_version, base_commit="base123")
        # Two calls: read the live base manifest, then write the snapshot.
        assert storage_open.call_count == 2

    @mock.patch.object(BuildMediaFileSystemStorageTest, "exists", return_value=True)
    @mock.patch.object(BuildMediaFileSystemStorageTest, "open")
    def test_snapshot_is_kept_when_the_base_was_built_again(self, storage_open, storage_exists):
        """The base manifest is newer than the commit the PR was checked against."""
        self.base_build.commit = "newer456"
        self.base_build.save()
        storage_open.side_effect = [
            _mock_manifest(self.base_build.id, {"index.html": "fresh-hash"})(),
            mock.MagicMock(),
        ]
        snapshot_base_manifest(self.pr_version, self.base_version, base_commit="base123")
        # Only the read of the live base manifest, no write.
        assert storage_open.call_count == 1


class TestsGetBaseVersion(TestCase):
    def setUp(self):
        self.project = get(Project)
        self.latest = self.project.versions.get(slug=LATEST)
        self.latest.active = True
        self.latest.built = True
        self.latest.save()

    def test_defaults_to_latest(self):
        assert get_base_version(self.project) == self.latest

    def test_configured_base_version(self):
        version = get(Version, project=self.project, slug="v2", active=True, built=True)
        self.project.addons.options_base_version = version
        self.project.addons.save()
        assert get_base_version(self.project) == version

    def test_latest_not_active(self):
        self.latest.active = False
        self.latest.save()
        assert get_base_version(self.project) is None

    def test_latest_not_built(self):
        self.latest.built = False
        self.latest.save()
        assert get_base_version(self.project) is None

    def test_configured_base_version_not_built(self):
        version = get(Version, project=self.project, slug="v2", active=True, built=False)
        self.project.addons.options_base_version = version
        self.project.addons.save()
        # We don't fall back to latest when the configured version is unusable.
        assert get_base_version(self.project) is None

    def test_latest_deleted(self):
        self.latest.delete()
        assert get_base_version(self.project) is None
