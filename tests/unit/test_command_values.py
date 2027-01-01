# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Checks for URLs, paths, names and branches, and where requests use them."""

import pytest
from pydantic import ValidationError

from backend.api.local_terminals import CreateSessionRequest
from backend.api.platform_crons import PlatformCronCreate, PlatformCronUpdate
from backend.schemas.git import SSHKeyCreate
from backend.schemas.projects import ProjectConfigCreate, ProjectConfigUpdate
from backend.schemas.servers import (
    WorkerUserSetupRequest,
    WorkspaceServerCreate,
    WorkspaceServerUpdate,
)
from backend.schemas.sessions import CliSessionCreate
from backend.services.command_values import (
    quote_path,
    validate_git_ref,
    validate_git_url,
    validate_name,
    validate_path,
)
from backend.services.workspace.usernames import UsernameError, validate_username
from tests.shell_words import TEXT


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/owner/repo.git",
        "http://gitea.local:3000/owner/repo",
        "https://user:token@git.example.org/group/sub/repo.git",
        "ssh://git@git.example.org:2222/owner/repo.git",
        "git@github.com:owner/repo.git",
        "deploy@git.example.org:owner/repo",
        " git@github.com:owner/repo ",
    ],
)
def test_usual_git_urls_are_accepted(url):
    assert validate_git_url(url) == url.strip()


@pytest.mark.parametrize(
    "url",
    [
        "",
        "--upload-pack=x",
        "ext::sh -c x",
        "file:///etc",
        "/srv/repo",
        "ssh://-oOption=x/repo",
        "https://host/a b",
        "https://host/a\nb",
        "git@-oOption=x:repo",
        "x; y",
    ],
)
def test_other_git_urls_are_rejected(url):
    with pytest.raises(ValueError, match="git URL"):
        validate_git_url(url)


@pytest.mark.parametrize("path", ["/srv/my repo", "~/workspaces", "repo", "/home/dev/a-b_c.d"])
def test_usual_paths_are_accepted(path):
    assert validate_path(path) == path


@pytest.mark.parametrize("path", ["", "-x", "/a;b", "/a`b`", "/a\nb", "/a\n", TEXT])
def test_other_paths_are_rejected(path):
    with pytest.raises(ValueError, match="Path"):
        validate_path(path)


@pytest.mark.parametrize("name", ["", "-x", "a b", "a;b", "../key", "a/b", ".hidden", "a\n"])
def test_other_names_are_rejected(name):
    with pytest.raises(ValueError, match="Name"):
        validate_name(name)


def test_branches_may_not_look_like_options():
    assert validate_git_ref("feature/ai-12") == "feature/ai-12"
    for ref in ("", "--upload-pack=x", "-b", "a b", "a\n"):
        with pytest.raises(ValueError, match="branch"):
            validate_git_ref(ref)


def test_username_with_a_trailing_newline_is_rejected():
    with pytest.raises(UsernameError):
        validate_username("coder\n")


def test_quote_path_keeps_the_home_shortcut():
    assert quote_path("~/work spaces") == "~/'work spaces'"
    assert quote_path("~/") == "~/"
    assert quote_path("~") == "~"
    assert quote_path("/srv/repo") == "/srv/repo"
    assert quote_path("/srv/my repo") == "'/srv/my repo'"


_PROJECT = {"project_id": "p", "project_slug": "p", "repo_owner": "o", "repo_name": "r"}
_SERVER = {"name": "s", "hostname": "h"}
_CRON = {"name": "c", "schedule": "* * * * *", "prompt": "p"}


@pytest.mark.parametrize(
    ("model", "base", "field"),
    [
        (ProjectConfigCreate, _PROJECT, "workspace_path"),
        (ProjectConfigCreate, _PROJECT, "worker_user_override"),
        (ProjectConfigUpdate, {}, "workspace_path"),
        (ProjectConfigUpdate, {}, "worker_user_override"),
        (WorkspaceServerCreate, _SERVER, "worker_user"),
        (WorkspaceServerCreate, _SERVER, "workspace_root"),
        (WorkspaceServerUpdate, {}, "worker_user"),
        (WorkspaceServerUpdate, {}, "workspace_root"),
        (WorkerUserSetupRequest, {}, "username"),
        (CliSessionCreate, {"workspace_server_id": 1, "agent_name": "codex"}, "user_context"),
        (CliSessionCreate, {"workspace_server_id": 1}, "agent_name"),
        (CreateSessionRequest, {}, "agent_name"),
        (PlatformCronCreate, _CRON, "agent_name"),
        (PlatformCronUpdate, {}, "agent_name"),
        (SSHKeyCreate, {}, "name"),
    ],
)
def test_requests_reject_the_value(model, base, field):
    with pytest.raises(ValidationError) as error:
        model(**base, **{field: TEXT})
    assert error.value.errors()[0]["loc"] == (field,)


def test_workspace_folders_are_checked_one_by_one():
    assert WorkspaceServerUpdate(workspace_folders=["/a", "~/b"]).workspace_folders == ["/a", "~/b"]
    for model, base in ((WorkspaceServerCreate, _SERVER), (WorkspaceServerUpdate, {})):
        with pytest.raises(ValidationError):
            model(**base, workspace_folders=["/a", TEXT])


def test_empty_form_fields_stay_allowed():
    """The forms send an empty string for a field the user cleared."""
    assert WorkspaceServerUpdate(worker_user="", workspace_root="").worker_user == ""
    assert ProjectConfigUpdate(workspace_path="", worker_user_override="").workspace_path == ""
