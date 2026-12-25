# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Tests for ExportService."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import (
    AgentSettings,
    AppSetting,
    FlowPrompt,
    NotificationChannel,
    OllamaServer,
    ProjectConfig,
    WorkspaceServer,
)
from backend.services.backup.export_service import ExportService
from backend.services.backup.schema_version import CURRENT_SCHEMA_VERSION
from backend.services.backup.secret_handler import REDACTED, SecretMode


async def _seed(session: AsyncSession) -> None:
    ws = WorkspaceServer(
        name="ws-01",
        hostname="10.0.0.1",
        port=22,
        username="root",
        workspace_root="/workspaces",
        worker_user_password="secret-pw",
    )
    session.add(ws)
    await session.flush()

    ollama = OllamaServer(name="ollama-01", url="http://ollama:11434")
    session.add(ollama)
    await session.flush()

    session.add(AppSetting(key="theme", value={"mode": "dark"}))
    session.add(
        AgentSettings(
            agent_name="claude",
            display_name="Claude CLI",
            environment_vars={"ANTHROPIC_API_KEY": "sk-secret"},
        )
    )
    session.add(
        NotificationChannel(
            name="alerts",
            channel_type="telegram",
            config={"bot_token": "tok-secret", "chat_id": "123"},
            events=["run.completed"],
        )
    )
    session.add(
        FlowPrompt(name="implement", flow_type="implement", prompt="Implement {{run.title}}")
    )
    proj = ProjectConfig(
        project_id="proj-1",
        project_slug="proj-1",
        repo_owner="org",
        repo_name="repo",
    )
    session.add(proj)
    await session.flush()
    from backend.models.projects import ProjectWorkspaceServer

    session.add(
        ProjectWorkspaceServer(project_id=proj.project_id, workspace_server_id=ws.id, priority=0)
    )
    await session.commit()


@pytest.mark.asyncio
async def test_export_full_redacted(db_session: AsyncSession):
    await _seed(db_session)
    svc = ExportService(db_session)
    envelope = await svc.export_config(secret_mode=SecretMode.redacted)

    inner = envelope["agentickode_export"]
    assert inner["schema_version"] == CURRENT_SCHEMA_VERSION
    assert inner["secret_mode"] == "redacted"
    assert "encryption_salt" not in inner

    entities = inner["entities"]
    assert len(entities["workspace_servers"]) == 1
    ws = entities["workspace_servers"][0]
    assert ws["name"] == "ws-01"
    assert "id" not in ws
    assert "status" not in ws

    assert len(entities["project_configs"]) == 1
    proj = entities["project_configs"][0]
    # workspace_server association now via project_workspace_servers join table (Task 4)
    assert "workspace_server_id" not in proj

    assert len(entities["agent_settings"]) == 1
    ag = entities["agent_settings"][0]
    assert ag["environment_vars"]["ANTHROPIC_API_KEY"] == REDACTED

    assert len(entities["notification_channels"]) == 1
    nc = entities["notification_channels"][0]
    assert nc["config"]["bot_token"] == REDACTED


@pytest.mark.asyncio
async def test_export_encrypted(db_session: AsyncSession):
    await _seed(db_session)
    svc = ExportService(db_session)
    envelope = await svc.export_config(secret_mode=SecretMode.encrypted, password="test")
    inner = envelope["agentickode_export"]
    assert inner["secret_mode"] == "encrypted"
    assert "encryption_salt" in inner

    secret = inner["entities"]["notification_channels"][0]["config"]["bot_token"]
    assert secret not in (REDACTED, "tok-secret")


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [SecretMode.plaintext, SecretMode.encrypted, SecretMode.redacted])
async def test_worker_password_is_in_no_export(db_session: AsyncSession, mode: SecretMode):
    await _seed(db_session)
    envelope = await ExportService(db_session).export_config(secret_mode=mode, password="test")
    assert "worker_user_password" not in str(envelope)
    assert "secret-pw" not in str(envelope)


@pytest.mark.asyncio
async def test_export_selected_types(db_session: AsyncSession):
    await _seed(db_session)
    svc = ExportService(db_session)
    envelope = await svc.export_config(entity_types=["app_settings", "workspace_servers"])
    entities = envelope["agentickode_export"]["entities"]
    assert "app_settings" in entities
    assert "workspace_servers" in entities
    assert "project_configs" not in entities


@pytest.mark.asyncio
async def test_export_single_project(db_session: AsyncSession):
    await _seed(db_session)
    svc = ExportService(db_session)
    envelope = await svc.export_project("proj-1")
    entities = envelope["agentickode_export"]["entities"]
    assert len(entities["project_configs"]) == 1
    assert "workspace_servers" in entities


@pytest.mark.asyncio
async def test_export_project_not_found(db_session: AsyncSession):
    svc = ExportService(db_session)
    with pytest.raises(ValueError, match="not found"):
        await svc.export_project("nonexistent")
