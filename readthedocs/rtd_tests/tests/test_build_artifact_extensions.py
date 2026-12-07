from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from readthedocs.projects.tasks.builds import UpdateDocsTask


def test_get_valid_artifact_types_handles_files_without_extension_and_multi_dot(tmp_path):
    html_dir = tmp_path / "html"
    html_dir.mkdir()
    (html_dir / "index.html").write_text("ok")

    pdf_dir = tmp_path / "pdf"
    pdf_dir.mkdir()
    (pdf_dir / "README").write_text("no extension")

    epub_dir = tmp_path / "epub"
    epub_dir.mkdir()
    (epub_dir / "my.docs.epub").write_text("multi dot")

    artifact_dirs = {
        "html": str(html_dir),
        "pdf": str(pdf_dir),
        "epub": str(epub_dir),
        "htmlzip": str(tmp_path / "missing_htmlzip"),
    }

    task = UpdateDocsTask.__new__(UpdateDocsTask)
    task.data = SimpleNamespace(
        project=SimpleNamespace(
            slug="my-project",
            artifact_path=lambda version, type_: artifact_dirs[type_],
        ),
        version=SimpleNamespace(slug="latest"),
    )

    with patch("readthedocs.projects.tasks.builds.assert_path_is_inside_docroot"):
        valid = task.get_valid_artifact_types()

    assert valid == ["html", "pdf", "epub"]
    assert (pdf_dir / "my-project").exists()
    assert not (pdf_dir / "README").exists()
    assert (epub_dir / "my-project.epub").exists()
    assert not (epub_dir / "my.docs.epub").exists()
