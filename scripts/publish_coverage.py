"""Prepare coverage artifacts and publish only to a configured Pages source."""

import argparse
import base64
from datetime import UTC, datetime
import http.client
import importlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import tarfile
from typing import Any, Protocol
from urllib.parse import quote


class Api(Protocol):
    """GitHub REST request boundary for publication and offline tests."""

    def __call__(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Return the decoded response or raise on a failed request."""
        ...


def _prefix(value: str) -> str:
    if not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", part) for part in value.split("/")):
        raise ValueError("Invalid Pages prefix")
    return value


def _files(root: Path) -> list[Path]:
    files = sorted(root.rglob("*"))
    if root.is_symlink() or any(path.is_symlink() for path in files):
        raise ValueError("Coverage bundle must not contain symlinks")
    return [path for path in files if path.is_file()]


def build_bundle(
    coverage_xml: Path,
    html_index: Path,
    artifact_directory: Path,
    prefix: str,
    run: dict[str, str],
) -> Path:
    """Prepare the existing report, summary, shield and compressed bundle."""
    prefix = _prefix(prefix)
    run_id = run.get("run_id") or "bundle"
    if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
        raise ValueError("Invalid coverage run identifier")
    if not html_index.is_file() or not coverage_xml.is_file():
        raise ValueError("Coverage XML and HTML index are required")
    _files(html_index.parent)
    if artifact_directory.resolve().is_relative_to(html_index.parent.resolve()):
        raise ValueError("Coverage artifact must be outside its HTML source")
    # Load the artifact-only dependency lazily; the publishing job needs only stdlib.
    root = importlib.import_module("defusedxml.ElementTree").parse(
        coverage_xml, forbid_dtd=True
    ).getroot()
    rate = float(root.attrib["line-rate"])
    if not math.isfinite(rate) or not 0 <= rate <= 1:
        raise ValueError("Invalid coverage line rate")
    percent = rate * 100
    bundle = artifact_directory / "bundle"
    latest = bundle / prefix / "latest"
    latest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(html_index.parent, latest)
    shutil.copyfile(coverage_xml, latest / "coverage.xml")
    summary = {"generated_at": datetime.now(UTC).isoformat(), "coverage_percent": percent, "run": run}
    shield = {"schemaVersion": 1, "label": "coverage", "message": f"{percent:.2f}%", "color": "brightgreen" if percent >= 90 else "orange"}
    for name, value in (("summary.json", summary), ("shields.json", shield)):
        (latest / name).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    with tarfile.open(artifact_directory / f"coverage-{run_id}.tar.gz", "w:gz") as archive:
        archive.add(latest, arcname=f"{prefix}/latest")
    return bundle


def github_api(method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Request a fixed GitHub API host without following redirects."""
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise ValueError("Pages publication requires an explicitly authorized GitHub token")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "SolarVault-coverage-publisher",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    connection = http.client.HTTPSConnection("api.github.com", timeout=30)
    try:
        connection.request(method, path, body=json.dumps(payload) if payload is not None else None, headers=headers)
        response = connection.getresponse()
        body = response.read()
        if not 200 <= response.status < 300:
            raise RuntimeError(f"GitHub {method} {path} failed with HTTP {response.status}")
        return json.loads(body) if body else {}
    finally:
        connection.close()


def publish_bundle(
    bundle: Path, repository: str, branch: str, prefix: str, ref: str, api: Api
) -> dict[str, str]:
    """Replace only the report subtree and request the configured Pages build."""
    prefix = _prefix(prefix)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("Invalid GitHub repository")
    latest = bundle / prefix / "latest"
    files = _files(latest)
    if not (latest / "index.html").is_file() or not files:
        raise ValueError("Coverage bundle has no HTML index")
    base = f"/repos/{repository}"
    default_branch = api("GET", base)["default_branch"]
    if ref != f"refs/heads/{default_branch}":
        raise ValueError("Publication requires the trusted default branch")
    if not branch or branch == default_branch:
        raise ValueError("Pages branch must differ from the default branch")
    site = api("GET", f"{base}/pages")
    source = site.get("source", {})
    if site.get("build_type") != "legacy" or source.get("branch") != branch or source.get("path") not in {"/", "/docs"}:
        raise ValueError("Configured branch-based Pages source does not match the requested branch")
    branch_ref = f"heads/{quote(branch, safe='')}"
    head = api("GET", f"{base}/git/ref/{branch_ref}")["object"]["sha"]
    base_tree = api("GET", f"{base}/git/commits/{head}")["tree"]["sha"]
    entries = []
    for path in files:
        blob = api("POST", f"{base}/git/blobs", {"content": base64.b64encode(path.read_bytes()).decode("ascii"), "encoding": "base64"})
        entries.append({"path": path.relative_to(latest).as_posix(), "mode": "100644", "type": "blob", "sha": blob["sha"]})
    report_tree = api("POST", f"{base}/git/trees", {"tree": entries})["sha"]
    report_path = f"{source['path'].strip('/')}/{prefix}/latest".lstrip("/")
    tree = api("POST", f"{base}/git/trees", {"base_tree": base_tree, "tree": [{"path": report_path, "mode": "040000", "type": "tree", "sha": report_tree}]})["sha"]
    commit = head
    if tree != base_tree:
        commit = api("POST", f"{base}/git/commits", {"message": "Publish SolarVault coverage report", "tree": tree, "parents": [head]})["sha"]
        updated = api("PATCH", f"{base}/git/refs/{branch_ref}", {"sha": commit, "force": False})
        if updated["object"]["sha"] != commit:
            raise RuntimeError("Pages branch update did not return the expected commit")
    build = api("POST", f"{base}/pages/builds")
    return {"commit": commit, "build_status": build["status"], "build_url": build["url"]}


def main() -> int:
    """Build an artifact or publish an already prepared, trusted artifact."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("artifact", "pages"), default="artifact")
    parser.add_argument("--coverage-xml", type=Path)
    parser.add_argument("--coverage-html-index", type=Path)
    parser.add_argument("--artifact-directory", type=Path, required=True)
    parser.add_argument("--pages-branch", default="gh-pages")
    parser.add_argument("--pages-prefix", default="coverage")
    parser.add_argument("--run-id", default="")
    parser.add_argument("--run-attempt", default="")
    parser.add_argument("--commit-sha", default="")
    parser.add_argument("--ref", default="")
    args = parser.parse_args()
    if args.mode == "artifact":
        if args.coverage_xml is None or args.coverage_html_index is None:
            parser.error("artifact mode requires coverage XML and HTML index")
        build_bundle(args.coverage_xml, args.coverage_html_index, args.artifact_directory, args.pages_prefix, {"run_id": args.run_id, "run_attempt": args.run_attempt, "commit_sha": args.commit_sha, "ref": args.ref})
    else:
        result = publish_bundle(args.artifact_directory / "bundle", os.environ["GITHUB_REPOSITORY"], args.pages_branch, args.pages_prefix, os.environ["GITHUB_REF"], github_api)
        # A queued build is not yet a deployed site; record its actual receipt.
        print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
