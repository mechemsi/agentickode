# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""These tests change users and system folders, so they run only with ``make test-root``."""

import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.worker.phases import _helpers

USER = "wuser"


def pytest_collection_modifyitems(items):
    if os.environ.get("ROOT_TESTS") == "1" and os.geteuid() == 0:
        return
    for item in items:
        if Path(__file__).parent in item.path.parents:
            item.add_marker(pytest.mark.skip(reason="needs a throwaway container: make test-root"))


def sh(cmd: str, user: str | None = None) -> str:
    argv = ["runuser", "-l", user, "-c", cmd] if user else ["bash", "-c", cmd]
    done = subprocess.run(argv, capture_output=True, text=True, cwd="/")
    assert done.returncode == 0, f"{cmd}\n{done.stdout}{done.stderr}"
    return done.stdout


@pytest.fixture
def root_dir():
    """A folder that only root can write to, like /workspaces on a server."""
    if subprocess.run(["id", USER], capture_output=True).returncode != 0:
        sh(f"useradd -m -s /bin/bash {USER}")
        sh("git config --global user.name t && git config --global user.email t@t.t", USER)
        sh("git config --global init.defaultBranch main", USER)
    path = Path("/srv/ws")
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, mode=0o755)
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def repo(root_dir):
    """A clone that belongs to the worker user, with one commit."""
    path = root_dir / "app"
    path.mkdir()
    sh(f"chown {USER}: {path}")
    sh(f"cd {path} && git init -q && echo a > a.txt && git add . && git commit -qm one", USER)
    return path


@pytest.fixture
def run_on_local_server(monkeypatch):
    """Returns ``run, session`` of a project on the local server with a worker user."""

    def make(workspace: object, worker_user: str | None = USER):
        server = SimpleNamespace(
            id=1, server_type="local", worker_user=worker_user, workspace_root="/srv/ws"
        )
        project = SimpleNamespace(worker_user_override=None, local_path=None)
        monkeypatch.setattr(_helpers, "get_workspace_server", AsyncMock(return_value=server))
        monkeypatch.setattr(_helpers, "get_project_config", AsyncMock(return_value=project))
        run = MagicMock(id=1, workspace_path=str(workspace), project_id="p")
        return run, MagicMock()

    return make
