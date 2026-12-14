"""Check that optional coverage publication is real and narrowly scoped."""

import json
import tarfile
from typing import TYPE_CHECKING
from unittest.mock import Mock

from defusedxml.common import DefusedXmlException
import pytest
from scripts.publish_coverage import build_bundle, publish_bundle

if TYPE_CHECKING:
    from pathlib import Path


def test_bundle_preserves_nested_assets_and_report_metadata(tmp_path: Path) -> None:
    """The prepared artifact retains all coverage files and run metadata."""
    html = tmp_path / "html"
    (html / "assets").mkdir(parents=True)
    (html / "index.html").write_text("<html>coverage</html>")
    (html / "assets" / "image.png").write_bytes(b"\x00\xff")
    xml = tmp_path / "coverage.xml"
    xml.write_text('<coverage line-rate="0.875"/>')
    out = tmp_path / "out"

    bundle = build_bundle(xml, html / "index.html", out, "coverage", {"run_id": "42"})

    latest = bundle / "coverage/latest"
    assert (latest / "assets/image.png").read_bytes() == b"\x00\xff"
    assert json.loads((latest / "summary.json").read_text())[
        "coverage_percent"
    ] == pytest.approx(87.5)
    assert json.loads((latest / "summary.json").read_text())["run"]["run_id"] == "42"
    assert (latest / "coverage.xml").read_bytes() == xml.read_bytes()
    with tarfile.open(out / "coverage-42.tar.gz") as archive:
        assert "coverage/latest/index.html" in archive.getnames()


def test_unsafe_prefix_cannot_escape_bundle(tmp_path: Path) -> None:
    """A traversal prefix is rejected before any report file is written."""
    with pytest.raises(ValueError, match="prefix"):
        build_bundle(tmp_path / "x", tmp_path / "y", tmp_path / "out", "../main", {})
    assert not (tmp_path / "out").exists()


def _publication_fixture(tmp_path: Path) -> tuple[Path, Mock]:
    bundle = tmp_path / "bundle"
    target = bundle / "coverage/latest"
    target.mkdir(parents=True)
    (target / "index.html").write_text("report")
    api = Mock(
        side_effect=[
            {"default_branch": "main"},
            {"build_type": "legacy", "source": {"branch": "gh-pages", "path": "/"}},
            {"object": {"sha": "old-commit"}},
            {"tree": {"sha": "old-tree"}},
            {"sha": "blob"},
            {"sha": "report-tree"},
            {"sha": "new-tree"},
            {"sha": "new-commit"},
            {"object": {"sha": "new-commit"}},
            {
                "status": "queued",
                "url": "https://api.github.com/repos/owner/repo/pages/builds/1",
            },
        ]
    )
    return bundle, api


def test_publish_preserves_other_paths_and_requests_build(tmp_path: Path) -> None:
    """Publish the report subtree without replacing unrelated site contents."""
    bundle, api = _publication_fixture(tmp_path)

    result = publish_bundle(
        bundle, "owner/repo", "gh-pages", "coverage", "refs/heads/main", api
    )

    assert result["commit"] == "new-commit"
    assert result["build_status"] == "queued"
    calls = api.call_args_list
    assert calls[6].args[2] == {
        "base_tree": "old-tree",
        "tree": [
            {
                "path": "coverage/latest",
                "mode": "040000",
                "type": "tree",
                "sha": "report-tree",
            }
        ],
    }
    assert calls[8].args[2] == {"sha": "new-commit", "force": False}
    assert calls[9].args[:2] == ("POST", "/repos/owner/repo/pages/builds")


@pytest.mark.parametrize("branch", ["main", "other"])
def test_wrong_pages_target_never_writes(tmp_path: Path, branch: str) -> None:
    """The configured Pages branch, not the integration branch, is writable."""
    bundle, api = _publication_fixture(tmp_path)
    with pytest.raises(ValueError, match=r"Pages|branch"):
        publish_bundle(bundle, "owner/repo", branch, "coverage", "refs/heads/main", api)
    assert all(call.args[0] == "GET" for call in api.call_args_list)


def test_pr_head_never_receives_publication(tmp_path: Path) -> None:
    """Publication must not use a pull request checkout."""
    bundle, api = _publication_fixture(tmp_path)
    with pytest.raises(ValueError, match="trusted"):
        publish_bundle(
            bundle, "owner/repo", "gh-pages", "coverage", "refs/pull/42/merge", api
        )
    assert all(call.args[0] == "GET" for call in api.call_args_list)


def test_failed_nonforce_update_does_not_request_build(tmp_path: Path) -> None:
    """A concurrent branch update fails closed instead of forcing a push."""
    bundle, api = _publication_fixture(tmp_path)
    responses = list(api.side_effect)
    responses[8] = RuntimeError("reference changed")
    api.side_effect = responses
    with pytest.raises(RuntimeError, match="reference changed"):
        publish_bundle(
            bundle, "owner/repo", "gh-pages", "coverage", "refs/heads/main", api
        )
    assert not any(
        call.args[1].endswith("/pages/builds") for call in api.call_args_list
    )


def test_coverage_xml_rejects_entity_expansion(tmp_path: Path) -> None:
    """Reject entity declarations before creating a publishable report."""
    html = tmp_path / "html"
    html.mkdir()
    index = html / "index.html"
    index.write_text("report")
    xml = tmp_path / "coverage.xml"
    xml.write_text(
        '<!DOCTYPE coverage [<!ENTITY rate "0.99">]>'
        '<coverage line-rate="&rate;"/>'
    )
    out = tmp_path / "out"
    with pytest.raises(DefusedXmlException):
        build_bundle(xml, index, out, "coverage", {})
    assert not out.exists()
