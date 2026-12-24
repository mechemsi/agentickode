# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Parse git URLs into provider, owner, repo components."""

import logging
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlparse

from backend.config import settings

logger = logging.getLogger("agentickode.git.url_parser")

_HOST_TO_PROVIDER: dict[str, str] = {
    "github.com": "github",
    "gitlab.com": "gitlab",
    "bitbucket.org": "bitbucket",
}
_PROVIDERS = {"github", "gitlab", "gitea", "bitbucket"}

# SSH URL pattern: git@host:owner/repo(.git)? where a GitLab owner may hold subgroups
_SSH_RE = re.compile(r"^git@([^:]+):([^/]+(?:/[^/]+)*)/([^/]+?)(?:\.git)?$")


@dataclass
class ParsedGitUrl:
    provider: str  # "github" | "gitlab" | "gitea" | "bitbucket" | "unknown"
    owner: str
    repo: str
    host: str  # raw hostname


def _provider_from_host(host: str) -> str:
    host = host.lower()
    if host in _HOST_TO_PROVIDER:
        return _HOST_TO_PROVIDER[host]
    configured = _configured_host_providers()
    if host in configured:
        return configured[host]
    if host == _gitea_location()[0]:
        return "gitea"
    return "unknown"


def _gitea_location() -> tuple[str | None, str]:
    """Host and installation path of GITEA_URL, or no host when it is malformed."""
    try:
        parsed = urlparse(settings.gitea_url)
        return parsed.hostname, parsed.path.strip("/")
    except ValueError:
        logger.warning("Ignoring malformed GITEA_URL")
        return None, ""


def _split_repo_path(path: str, provider: str, host: str) -> tuple[str, str]:
    """Split the path of an HTTP(S) clone URL into owner and repo ("" when missing)."""
    if provider == "gitlab":
        # Everything before the last segment is the namespace; "/-/" starts GitLab's own pages.
        # Decoded here because the branch lookup encodes the whole project path itself.
        project_path = f"{unquote(path)}/".split("/-/")[0].strip("/")
        owner, _, repo = project_path.rpartition("/")
        return owner, repo.removesuffix(".git")
    if provider == "gitea":
        gitea_host, prefix = _gitea_location()
        if prefix and host == gitea_host:
            path = path.removeprefix(f"{prefix}/")
    owner, _, rest = path.partition("/")
    return owner, rest.split("/")[0]


def _configured_host_providers() -> dict[str, str]:
    """Parse GIT_HOST_PROVIDERS (``host=provider`` pairs, comma separated)."""
    providers: dict[str, str] = {}
    for entry in filter(None, map(str.strip, settings.git_host_providers.split(","))):
        host, _, provider = (part.strip().lower() for part in entry.partition("="))
        if host and provider in _PROVIDERS:
            providers[host] = provider
        else:
            logger.warning("Ignoring invalid GIT_HOST_PROVIDERS entry: %r", entry)
    return providers


def parse_git_url(url: str) -> ParsedGitUrl:
    """Parse a git URL (SSH or HTTPS/HTTP) into its components.

    Supported formats:
        git@github.com:owner/repo.git
        git@github.com:owner/repo
        https://github.com/owner/repo.git
        https://github.com/owner/repo
        http://github.com/owner/repo

    Raises:
        ValueError: if the URL cannot be parsed into owner/repo parts.
    """
    url = url.strip().rstrip("/")

    # --- SSH format ---
    m = _SSH_RE.match(url)
    if m:
        host, owner, repo = m.group(1), m.group(2), m.group(3)
        provider = _provider_from_host(host)
        if "/" in owner and provider != "gitlab":
            raise ValueError(f"Could not extract owner/repo from SSH URL: {url!r}")
        return ParsedGitUrl(
            provider=provider,
            owner=owner,
            repo=repo,
            host=host,
        )

    # --- HTTPS / HTTP format ---
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http"):
        raise ValueError(
            f"Unsupported URL format (expected git@host:owner/repo or https://host/owner/repo): {url!r}"
        )

    host = parsed.hostname or ""
    if not host:
        raise ValueError(f"Could not determine host from URL: {url!r}")

    # Strip outer slashes (one may precede a query or fragment), strip trailing .git
    path = parsed.path.strip("/")
    if path.endswith(".git"):
        path = path[: -len(".git")]

    provider = _provider_from_host(host)
    owner, repo = _split_repo_path(path, provider, host)
    if not all(owner.split("/")) or not repo:
        raise ValueError(f"Could not extract owner/repo from URL path {parsed.path!r} in: {url!r}")

    return ParsedGitUrl(
        provider=provider,
        owner=owner,
        repo=repo,
        host=host,
    )
