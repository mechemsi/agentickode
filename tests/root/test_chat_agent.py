# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""What a chat agent that runs as another user gets from the backend."""

import os
import subprocess

import pytest

from backend.services.chat.agent_process import _wrap_runuser

from .conftest import USER


@pytest.mark.usefixtures("root_dir")  # makes the user
def test_it_gets_its_token_and_the_address_and_nothing_else():
    shown = 'echo "$(id -un) $AGENTICKODE_TOKEN $AGENTICKODE_URL [$DATABASE_URL]"'
    env = {
        **os.environ,
        "AGENTICKODE_TOKEN": "t",
        "AGENTICKODE_URL": "http://x",
        "DATABASE_URL": "secret",
    }
    done = subprocess.run(
        _wrap_runuser(shown, USER), shell=True, env=env, capture_output=True, text=True
    )
    assert done.stdout.strip() == f"{USER} t http://x []", done.stderr
