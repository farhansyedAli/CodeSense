"""Parsing and normalization for GitHub repository and branch URLs."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit


@dataclass(frozen=True)
class GitHubRepositoryUrl:
    owner: str
    repository: str
    branch: str | None = None

    @property
    def name(self) -> str:
        return f"{self.owner}/{self.repository}"

    @property
    def clone_url(self) -> str:
        owner = quote(self.owner, safe="")
        repository = quote(self.repository, safe="")
        return f"https://github.com/{owner}/{repository}.git"

    @property
    def canonical_url(self) -> str:
        url = f"https://github.com/{self.owner.lower()}/{self.repository.lower()}"
        if self.branch is not None:
            url += f"/tree/{quote(self.branch, safe='')}"
        return url


def parse_github_url(url: str) -> GitHubRepositoryUrl:
    """Parse a repository URL or a root-level GitHub branch URL.

    Branch names containing slashes must have those slashes URL-encoded so
    they remain distinct from a GitHub tree subdirectory.
    """
    value = url.strip()
    if not value:
        raise ValueError("A GitHub repository URL is required.")
    if "://" not in value:
        value = f"https://{value.lstrip('/')}"

    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https") or parsed.netloc.lower() not in (
        "github.com",
        "www.github.com",
    ):
        raise ValueError("URL must point to github.com.")

    parts = [unquote(part) for part in parsed.path.strip("/").split("/") if part]
    if len(parts) < 2:
        raise ValueError("URL must include a GitHub owner and repository.")

    owner, repository = parts[:2]
    if repository.lower().endswith(".git"):
        repository = repository[:-4]
    if not owner or not repository:
        raise ValueError("URL must include a GitHub owner and repository.")

    branch = None
    if len(parts) == 2:
        pass
    elif len(parts) == 4 and parts[2] == "tree" and parts[3]:
        branch = parts[3]
    else:
        raise ValueError(
            "Use a repository URL or /tree/<branch> URL; URL-encode slashes "
            "inside branch names and omit subfolder paths."
        )

    return GitHubRepositoryUrl(owner=owner, repository=repository, branch=branch)
