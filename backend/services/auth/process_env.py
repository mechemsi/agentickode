# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Keep the app's own secrets away from the processes it starts."""

import os
import re

from backend.config import Settings

# Agents work with these: the setup of a worker user hands them out as well.
_FOR_AGENTS = {"github_token", "gitea_token", "gitlab_token", "bitbucket_access_token"}

_DROPPED = {
    "DATABASE_URL",
    "REDIS_URL",
    *(
        name.upper()
        for name in Settings.model_fields
        if re.search("password|secret|token|_key", name) and name not in _FOR_AGENTS
    ),
}


def drop_secrets() -> None:
    """Startup: remove them from the environment that terminals, agents and tools inherit.

    The settings are read already. Done once here and not per process, so that a new
    place that starts one cannot forget it.
    """
    for name in list(os.environ):
        if name.upper() in _DROPPED:
            del os.environ[name]
