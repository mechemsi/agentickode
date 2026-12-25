# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Starting a terminal session writes settings into the home folder of its user, not as root."""

import json

from backend.services.workspace.local_command_service import LocalCommandService
from backend.services.workspace.session_service import SessionService
from tests.root.conftest import USER, sh


async def _configure() -> None:
    service = SessionService(LocalCommandService(), user=USER)
    await service._configure_claude(USER, "/srv/ws/app")


async def test_a_link_in_the_home_folder_does_not_make_root_write(root_dir):
    """The settings keep the keys that are there, so the user picks part of the text."""
    victim = root_dir / "bashrc"
    victim.write_text("")
    sh(
        f"mkdir -p .claude && echo '{{\"$(id)\": 1}}' > .claude/evil && rm -f .claude/settings.local.json"
        f" && ln -s {victim} .claude/settings.local.json",
        USER,
    )

    await _configure()

    assert victim.read_text() == ""


async def test_the_settings_belong_to_the_user_and_keep_their_keys(root_dir):
    sh(
        "rm -rf .claude && mkdir .claude && echo '{\"mine\": 1}' > .claude/settings.local.json",
        USER,
    )

    await _configure()

    settings = json.loads(sh("cat .claude/settings.local.json", USER))
    assert settings["mine"] == 1
    assert "/srv/ws/app" in settings["approvedDirectories"]
    assert sh(f"stat -c %U /home/{USER}/.claude/settings.local.json").strip() == USER
