from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from indexing.github_url import parse_github_url  # noqa: E402
from indexing import pipeline  # noqa: E402
from app.services import repository_service  # noqa: E402


def test_parse_branch_url_preserves_branch_and_clone_url():
    parsed = parse_github_url(
        "https://github.com/farhansyedAli/CodeSense/tree/prototype_1"
    )

    assert parsed.name == "farhansyedAli/CodeSense"
    assert parsed.branch == "prototype_1"
    assert parsed.clone_url == "https://github.com/farhansyedAli/CodeSense.git"
    assert parsed.canonical_url == (
        "https://github.com/farhansyedali/codesense/tree/prototype_1"
    )


def test_parse_repository_url_without_branch():
    parsed = parse_github_url("github.com/Owner/Repo.git/")

    assert parsed.branch is None
    assert parsed.clone_url == "https://github.com/Owner/Repo.git"
    assert parsed.canonical_url == "https://github.com/owner/repo"


def test_branch_names_with_slashes_can_be_url_encoded():
    parsed = parse_github_url(
        "https://github.com/owner/repo/tree/feature%2Fsearch"
    )

    assert parsed.branch == "feature/search"
    assert parsed.canonical_url == (
        "https://github.com/owner/repo/tree/feature%2Fsearch"
    )


def test_accepts_branch_url_with_trailing_slash():
    parsed = parse_github_url("https://github.com/owner/repo/tree/main/")

    assert parsed.branch == "main"

def test_rejects_unencoded_slash_branch_and_subfolder_paths():
    with pytest.raises(ValueError, match="URL-encode slashes"):
        parse_github_url("https://github.com/owner/repo/tree/feature/search")
    with pytest.raises(ValueError, match="URL-encode slashes"):
        parse_github_url("https://github.com/owner/repo/tree/main/backend")


def test_repository_identity_includes_branch():
    base = "https://github.com/owner/repo"
    branch = "https://github.com/owner/repo/tree/prototype_1"

    assert repository_service.normalize_url(base) != (
        repository_service.normalize_url(branch)
    )


def test_find_by_url_does_not_reuse_a_different_branch():
    main_repo = SimpleNamespace(
        name="owner/repo",
        url="https://github.com/owner/repo",
    )

    class FakeResult:
        def scalars(self):
            return iter([main_repo])

    class FakeDatabase:
        async def execute(self, _query):
            return FakeResult()

    result = asyncio.run(
        repository_service.find_by_url(
            FakeDatabase(),
            "https://github.com/owner/repo/tree/prototype_1",
        )
    )

    assert result is None


def test_clone_repository_passes_branch_to_git(monkeypatch, tmp_path):
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[1:3] == ["-C", str(tmp_path / "repo-id")]:
            return SimpleNamespace(returncode=0, stderr="", stdout="test-commit\n")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(pipeline, "REPOS_DIR", tmp_path)
    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)

    target = pipeline.clone_repository(
        "https://github.com/owner/repo/tree/prototype_1", "repo-id"
    )

    assert calls == [
        [
            "git", "clone", "--depth=1", "--branch", "prototype_1",
            "--single-branch", "https://github.com/owner/repo.git",
            str(target),
        ],
        ["git", "-C", str(target), "rev-parse", "HEAD"],
    ]
