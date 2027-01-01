# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Checks for values that end up in commands on a workspace server.

Every command quotes its values. These checks come before that: they reject a value that
could not be a URL, path, name or branch, or that a tool would read as one of its options.
"""

from __future__ import annotations

import re
import shlex

_GIT_URL_RE = re.compile(
    r"(?:https?|ssh)://[^\s\x00-\x1f\x7f/-][^\s\x00-\x1f\x7f]*"
    r"|[A-Za-z0-9_][A-Za-z0-9._-]*@[A-Za-z0-9\[][A-Za-z0-9.:\]_-]*:[^\s\x00-\x1f\x7f]+"
)
_PATH_RE = re.compile(r"[^-\x00-\x1f\x7f`$;&|<>\"'\\(){}*?!][^\x00-\x1f\x7f`$;&|<>\"'\\(){}*?!]*")
_NAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,63}")
_REPO_NAME_RE = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9._-]{0,254}")
_GIT_REF_RE = re.compile(r"[^-\s\x00-\x1f\x7f][^\s\x00-\x1f\x7f]*")


def _checked(pattern: re.Pattern[str], value: str, message: str) -> str:
    if not pattern.fullmatch(value):
        raise ValueError(f"{message}: {value!r}")
    return value


def validate_git_url(url: str) -> str:
    """Accept https, http, ssh and ``user@host:path`` repository URLs."""
    return _checked(_GIT_URL_RE, url.strip(), "Not a supported git URL")


def validate_path(path: str) -> str:
    """Accept a path without control or shell characters. Spaces are fine."""
    return _checked(_PATH_RE, path, "Path has characters that are not allowed")


def validate_name(name: str) -> str:
    """Accept an agent or key name: letters, digits, dot, dash and underscore."""
    return _checked(_NAME_RE, name, "Name may hold only letters, digits, '.', '-' and '_'")


def validate_repo_name(name: str) -> str:
    """Accept one folder name: runs of the repository work in a folder of that name."""
    message = "Repository name may hold only letters, digits, '.', '-' and '_'"
    if name in (".", ".."):
        raise ValueError(f"{message}: {name!r}")
    return _checked(_REPO_NAME_RE, name, message)


def validate_project_id(project_id: str) -> str:
    """Accept names with a slash between them, such as ``owner/repo``: it becomes a folder."""
    for part in project_id.split("/"):
        validate_repo_name(part)
    return project_id


def validate_git_ref(ref: str) -> str:
    """Accept a branch name that git cannot read as an option."""
    return _checked(_GIT_REF_RE, ref, "Not a valid branch name")


def quote_path(path: str) -> str:
    """Quote a path for the shell, keeping a leading ``~/`` working."""
    if path == "~":
        return path
    if path.startswith("~/"):
        return "~/" + shlex.quote(path[2:]) if path[2:] else path
    return shlex.quote(path)
