# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Which agents a flow can run, per flow mode."""

import pytest

from backend.models import AgentSettings
from backend.services.agent_resolver import can_run_agent


@pytest.mark.parametrize(
    "agent,mode,expected",
    [
        ("claude", "task", True),
        ("codex", "generate", True),
        ("openhands", "generate", True),
        ("no-such-agent", "task", False),
        # No generate template, and a task template with fields a flow does not fill.
        ("claude_episodic", "generate", False),
        ("claude_episodic", "task", False),
    ],
)
async def test_built_in_templates(db_session, agent, mode, expected):
    assert await can_run_agent(agent, mode, db_session) is expected


@pytest.mark.parametrize(
    "template,expected",
    [
        ("claude < {prompt_file}", True),
        # Valid only for a non-empty path, which is what the adapter always passes.
        ("claude --root {prompt_file[0]} < {prompt_file}", True),
        ("claude {unknown_field}", False),
        ("claude {", False),
        ("claude {prompt_file.name}", False),
        ("claude {prompt_file[name]}", False),
    ],
)
async def test_templates_from_agent_settings_are_used(db_session, template, expected):
    db_session.add(
        AgentSettings(
            agent_name="claude_episodic",
            display_name="Episodic",
            command_templates={"generate": template},
        )
    )
    await db_session.commit()

    assert await can_run_agent("claude_episodic", "generate", db_session) is expected


async def test_task_template_may_index_its_paths(db_session):
    db_session.add(
        AgentSettings(
            agent_name="claude",
            display_name="Claude",
            command_templates={"task": "claude {workspace[0]} {instruction_file[0]}"},
        )
    )
    await db_session.commit()

    assert await can_run_agent("claude", "task", db_session) is True
