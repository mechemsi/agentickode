# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""What the token of a terminal does not open, over the API and over the MCP server.

Commands on the local server run as the backend, root in the container. A terminal with a
run-as user must not get there with its token.
"""

import asyncio
import socket
from unittest.mock import AsyncMock

import httpx2
import pytest
import uvicorn
from fastapi import HTTPException
from fastmcp import Client
from fastmcp.client.transports import SSETransport
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.config import settings
from backend.main import app
from backend.mcp.tools import projects
from backend.models import (
    AgentSettings,
    ProjectConfig,
    ProjectWorkspaceServer,
    TaskRun,
    WorkspaceServer,
)
from backend.models.agents import MonitoringRule, ScheduledTask
from backend.models.automation_rules import AutomationRule
from backend.repositories.auth_repo import AuthRepository
from backend.services.auth.access import SESSION_COOKIE
from backend.services.auth.terminal_request import is_terminal_request
from backend.services.workspace.local_command_service import LocalCommandService
from backend.services.workspace.ssh_service import SSHService

LOCAL, REMOTE = 1, 2


@pytest.fixture()
async def terminal(client, db_engine, db_session, monkeypatch):
    """The test client as an agent in a terminal, with a run-as user set."""
    sessions = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(settings, "auth_disabled", False)
    monkeypatch.setattr("backend.database.async_session", sessions)
    monkeypatch.setattr("backend.api.workspace_commands.async_session", sessions)
    monkeypatch.setattr("backend.api.agent_query.async_session", sessions)
    monkeypatch.setattr("backend.api.agent_control.async_session", sessions)
    monkeypatch.setattr(SSHService, "run_command", AsyncMock(return_value=("remote", "", 0)))
    db_session.add_all(
        [
            WorkspaceServer(
                id=LOCAL,
                name="platform",
                hostname="localhost",
                server_type="local",
                worker_user="coder",
            ),
            WorkspaceServer(id=REMOTE, name="remote", hostname="192.0.2.1"),
            AgentSettings(agent_name="claude", display_name="Claude"),
            *(
                ProjectConfig(project_id=name, project_slug=name, repo_owner="o", repo_name="r")
                for name in ("p", "on-local", "on-both", "nowhere")
            ),
        ]
    )
    await db_session.flush()
    db_session.add_all(
        ProjectWorkspaceServer(project_id=project, workspace_server_id=server)
        for project, server in (
            ("p", REMOTE),
            ("on-local", LOCAL),
            ("on-both", LOCAL),
            ("on-both", REMOTE),
        )
    )
    await db_session.commit()
    token = await AuthRepository(db_session).create_terminal_token("t")
    client.headers["Authorization"] = f"Bearer {token}"
    return client


@pytest.fixture()
async def listening(terminal, monkeypatch):
    """The address of a server that really listens."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", log_level="warning")
    )
    url = f"http://127.0.0.1:{port}"
    monkeypatch.setattr("backend.mcp.tools.projects._BASE_URL", url)
    running = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    yield url
    server.should_exit = True
    await running


@pytest.fixture()
async def mcp(terminal, listening):
    """An MCP client with the token of the terminal."""
    headers = {"Authorization": terminal.headers["Authorization"]}
    async with Client(SSETransport(f"{listening}/mcp/sse", headers=headers)) as mcp_client:
        yield mcp_client


async def _call(mcp, tool: str, **arguments):
    return await mcp.call_tool(tool, arguments, raise_on_error=False)


async def test_no_command_on_the_local_server(terminal):
    url = f"/api/workspace-servers/{LOCAL}"
    response = await terminal.post(f"{url}/exec", json={"command": "id -u"})
    assert response.status_code == 403, response.text
    for path in ("read-file?path=/etc/shadow", "ls?path=/root"):
        assert (await terminal.get(f"{url}/{path}")).status_code == 403


async def test_no_session_on_the_local_server(terminal):
    body = {"workspace_server_id": LOCAL, "agent_name": "claude", "user_context": "root"}
    assert (await terminal.post("/api/sessions", json=body)).status_code == 403


async def test_commands_on_other_servers_still_work(terminal):
    url = f"/api/workspace-servers/{REMOTE}/exec"
    response = await terminal.post(url, json={"command": "id"})
    assert response.json()["stdout"] == "remote"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("PUT", "/api/agents/claude"),
        ("POST", "/api/workspace-servers"),
        ("PUT", f"/api/workspace-servers/{REMOTE}"),
        ("DELETE", f"/api/workspace-servers/{REMOTE}"),
        ("POST", f"/api/workspace-servers/{REMOTE}/setup-worker-user"),
        ("POST", f"/api/workspace-servers/{REMOTE}/agents/install"),
    ],
)
async def test_no_change_to_servers_and_agents(terminal, method, path):
    assert (await terminal.request(method, path, json={})).status_code == 401


@pytest.mark.parametrize(
    "field",
    [
        {"worker_user_override": "root"},
        {"workspace_path": "/app"},
        {"local_path": "/app"},
        {"workspace_config": {"workspace_type": "new"}},
        {"workspace_server_ids": [LOCAL]},
        {"workspace_server_ids": [REMOTE, LOCAL]},
        {"workspace_server_ids": []},
    ],
)
async def test_a_project_keeps_its_user_and_place(terminal, field):
    assert (await terminal.put("/api/projects/p", json=field)).status_code == 403
    new = {"project_id": "n", "project_slug": "n", "repo_owner": "o", "repo_name": "r"}
    assert (await terminal.post("/api/projects", json=new | field)).status_code == 403


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("DELETE", "", None),
        ("PUT", "/instructions", {"content": "x"}),
        ("PUT", "/instructions/coding", {"content": "x"}),
        ("DELETE", "/instructions/coding", None),
        ("POST", "/secrets", {"name": "X", "value": "x"}),
        ("PUT", "/secrets/1", {"value": "x"}),
        ("DELETE", "/secrets/1", None),
    ],
)
async def test_a_project_its_instructions_and_secrets_stay(terminal, method, path, body):
    response = await terminal.request(method, f"/api/projects/p{path}", json=body)
    assert response.status_code == 403, response.text
    assert (await terminal.get("/api/projects/p")).status_code == 200


async def test_what_the_mcp_tools_change_in_a_project_still_works(terminal):
    body = {"autonomy_config": {"execution_mode": "hybrid"}}
    assert (await terminal.put("/api/projects/p", json=body)).status_code == 200


async def test_the_mcp_server_opens_no_more_than_the_token(mcp):
    for tool, arguments in {
        "run_workspace_command": {"server_id": LOCAL, "command": "id -u"},
        "configure_agent": {"agent_name": "claude", "enabled": False},
        "add_server": {"hostname": "x"},
    }.items():
        result = await _call(mcp, tool, **arguments)
        assert result.is_error, f"{tool}: {result.content}"
        assert "401" in str(result.content) or "403" in str(result.content), result.content


async def test_the_mcp_server_resumes_no_run_on_the_local_server(mcp, db_session):
    run = TaskRun(
        task_id="t",
        project_id="p",
        title="t",
        branch_name="b",
        workspace_path="r",
        workspace_server_id=LOCAL,
        repo_owner="o",
        repo_name="r",
        status="cancelled",
    )
    db_session.add(run)
    await db_session.commit()

    result = await _call(mcp, "resume_agent", run_id=run.id)

    assert result.is_error and "403" in str(result.content), result.content
    await db_session.refresh(run)
    assert run.status == "cancelled"


async def test_the_mcp_tools_still_work_with_the_token(mcp):
    for tool, arguments in {
        "list_projects": {},
        "list_servers": {},
        "list_agents": {},
        "get_health": {},
        "list_workspace_sessions": {},
        "create_automation_rule": {
            "project_id": "p",
            "name": "x",
            "event_source": "run_event",
            "event_filter": {},
            "action_type": "notify",
            "action_config": {},
        },
        "update_automation_rule": {"rule_id": 1, "enabled": False},
        "run_workspace_command": {"server_id": REMOTE, "command": "id"},
    }.items():
        result = await _call(mcp, tool, **arguments)
        assert not result.is_error, f"{tool}: {result.content}"


@pytest.mark.parametrize("path", ["/mcp/sse", "/api/projects", "/api/health"])
async def test_a_request_has_one_authorization_header(terminal, path):
    token = terminal.headers["Authorization"]
    del terminal.headers["Authorization"]
    headers = [("Authorization", token), ("Authorization", "Basic x")]
    for order in (headers, headers[::-1]):
        assert (await terminal.get(path, headers=order)).status_code == 400


async def test_the_mcp_server_uses_the_token_that_was_checked(terminal, listening, monkeypatch):
    """Whatever else the headers say: the internal token is for a login only."""
    monkeypatch.setattr("backend.api.auth_gate.has_two_logins", lambda connection: False)
    token = terminal.headers["Authorization"]

    class TwoHeaders(httpx2.Auth):
        def auth_flow(self, request):
            request.headers = httpx2.Headers(
                [
                    *request.headers.raw,
                    (b"authorization", token.encode()),
                    (b"authorization", b"Basic x"),
                ]
            )
            yield request

    async with Client(SSETransport(f"{listening}/mcp/sse", auth=TwoHeaders())) as two:
        result = await _call(two, "run_workspace_command", server_id=LOCAL, command="id -u")
    assert result.is_error, result.content
    assert "403" in str(result.content)


async def test_a_login_still_opens_the_mcp_server(terminal, listening, db_session):
    cookie = await AuthRepository(db_session).create_session()
    await db_session.commit()
    headers = {"Cookie": f"{SESSION_COOKIE}={cookie}"}
    async with Client(SSETransport(f"{listening}/mcp/sse", headers=headers)) as browser:
        result = await _call(browser, "configure_agent", agent_name="claude", enabled=False)
    assert not result.is_error, result.content


async def test_an_mcp_tool_outside_a_request_gets_no_token():
    with pytest.raises(RuntimeError):
        projects._auth_headers()


async def test_a_command_service_for_the_local_server_is_refused_wherever_it_is_made():
    caller = is_terminal_request.set(True)
    try:
        with pytest.raises(HTTPException):
            LocalCommandService()
    finally:
        is_terminal_request.reset(caller)


LOCAL_PROJECTS = ["on-local", "on-both", "nowhere"]


@pytest.mark.parametrize("project", LOCAL_PROJECTS)
async def test_no_run_on_the_local_server(terminal, db_session, project):
    run = {"project_id": project, "title": "t"}
    rule = {
        "name": "r",
        "event_source": "run_event",
        "action_type": "create_run",
    }
    task = {"name": "s", "schedule": "0 0 * * *", "task_description": "d"}
    monitoring = {"source": "sentry", "task_template": "t"}
    for path, body in {
        "runs": run,
        "runs/create-and-wait": run,
        f"projects/{project}/scheduled-tasks": task,
        f"projects/{project}/automation-rules": rule,
        "projects/p/automation-rules": rule | {"action_config": {"project_id": project}},
        f"projects/{project}/monitoring-rules": monitoring,
    }.items():
        response = await terminal.post(f"/api/{path}", json=body)
        assert response.status_code == 403, f"{path}: {response.text}"
    assert not (await db_session.execute(select(TaskRun))).first()


async def test_no_run_on_the_local_server_by_its_number(terminal):
    run = {"project_id": "p", "title": "t", "workspace_server_id": LOCAL}
    assert (await terminal.post("/api/runs", json=run)).status_code == 403


async def test_a_stored_run_or_task_is_not_started_on_the_local_server(terminal, db_session):
    def run(status):
        return TaskRun(
            task_id=status,
            project_id="p",
            title="t",
            branch_name="b",
            workspace_path="r",
            workspace_server_id=LOCAL,
            repo_owner="o",
            repo_name="r",
            status=status,
        )

    failed, waiting = run("failed"), run("awaiting_approval")
    task = ScheduledTask(
        project_id="on-local", name="s", schedule="0 0 * * *", task_description="d"
    )
    rule = AutomationRule(
        project_id="on-local",
        name="r",
        event_source="run_event",
        event_filter={},
        action_type="create_run",
        action_config={},
    )
    db_session.add_all([failed, waiting, task, rule])
    await db_session.commit()
    for method, path, body in (
        ("POST", f"runs/{failed.id}/retry", None),
        ("POST", f"runs/{failed.id}/restart", None),
        ("POST", f"runs/{failed.id}/terminal-action", {"action": "continue"}),
        ("POST", f"runs/{waiting.id}/approve", None),
        ("POST", f"runs/{waiting.id}/agent/resume", None),
        ("POST", f"scheduled-tasks/{task.id}/trigger", None),
        ("PUT", f"scheduled-tasks/{task.id}", {"task_description": "x"}),
        ("PUT", f"automation-rules/{rule.id}", {"name": "x"}),
    ):
        response = await terminal.request(method, f"/api/{path}", json=body)
        assert response.status_code == 403, f"{path}: {response.text}"


async def test_runs_on_other_servers_still_work(terminal):
    run = {"project_id": "p", "title": "t"}
    assert (await terminal.post("/api/runs", json=run)).status_code == 201
    task = {"name": "s", "schedule": "0 0 * * *", "task_description": "d"}
    response = await terminal.post("/api/projects/p/scheduled-tasks", json=task)
    assert response.status_code == 200, response.text


async def test_a_rule_of_a_terminal_types_nothing_into_other_terminals(terminal):
    rule = {
        "name": "r",
        "event_source": "run_event",
        "action_type": "send_to_session",
        "action_config": {"tmux_name": "main", "message": "id"},
    }
    response = await terminal.post("/api/projects/p/automation-rules", json=rule)
    assert response.status_code == 403


@pytest.mark.parametrize("name", ["/app", "..", ".", "a/b", "../app", "-x", "a b", "$(id)", ""])
async def test_a_repository_name_is_no_path(client, name):
    new = {"project_id": "n", "project_slug": "n", "repo_owner": "o", "repo_name": name}
    assert (await client.post("/api/projects", json=new)).status_code == 422


@pytest.mark.parametrize("project_id", ["/app", "..", "../app", "o/../../app", "o//r", "o/", ""])
async def test_a_project_id_leads_to_no_other_folder(client, project_id):
    new = {"project_id": project_id, "project_slug": "n", "repo_owner": "o", "repo_name": "r"}
    assert (await client.post("/api/projects", json=new)).status_code == 422


async def test_the_keys_in_agent_settings_are_not_shown(terminal, db_session):
    agent = (await db_session.execute(select(AgentSettings))).scalar_one()
    agent.environment_vars = {"API_KEY": "key-1"}
    agent.cli_flags = {"--api-key": "key-2"}
    agent.command_templates = {"task": "KEY=key-3 claude"}
    for name in ("install_cmd", "post_install_cmd", "check_cmd", "prereq_check"):
        setattr(agent, name, "curl -H key-4 x")
    await db_session.commit()
    for path in ("/api/agents", "/api/agents/claude"):
        response = await terminal.get(path)
        assert response.status_code == 200
        assert "claude" in response.text and "key-" not in response.text


async def test_queued_work_remembers_that_a_terminal_made_it(terminal, db_session):
    """The project can move to the local server before the work starts."""
    rule = {"name": "r", "event_source": "run_event", "action_type": "create_run"}
    for path, body in {
        "runs": {"project_id": "p", "title": "t"},
        "projects/p/scheduled-tasks": {
            "name": "s",
            "schedule": "0 0 * * *",
            "task_description": "d",
        },
        "projects/p/automation-rules": rule,
        "projects/p/monitoring-rules": {"source": "sentry", "task_template": "t"},
    }.items():
        response = await terminal.post(f"/api/{path}", json=body)
        assert response.status_code in (200, 201), f"{path}: {response.text}"
    for model in (TaskRun, ScheduledTask, AutomationRule, MonitoringRule):
        assert (await db_session.execute(select(model.from_terminal))).scalar_one(), model


async def test_a_task_or_rule_that_a_terminal_changes_gets_its_limits(terminal, db_session):
    task = ScheduledTask(project_id="p", name="s", schedule="0 0 * * *", task_description="d")
    rule = AutomationRule(
        project_id="p", name="r", event_source="run_event", action_type="create_run"
    )
    db_session.add_all([task, rule])
    await db_session.commit()
    assert not task.from_terminal and not rule.from_terminal

    for path in (f"scheduled-tasks/{task.id}", f"automation-rules/{rule.id}"):
        assert (await terminal.put(f"/api/{path}", json={"name": "x"})).status_code == 200

    await db_session.refresh(task)
    await db_session.refresh(rule)
    assert task.from_terminal and rule.from_terminal


async def test_a_run_to_wait_for_keeps_the_limits_too(terminal, listening, db_session):
    """It is made with the internal token."""
    body = {"project_id": "p", "title": "t", "description": "d", "timeout": 0}
    await terminal.post("/api/runs/create-and-wait", json=body)
    assert (await db_session.execute(select(TaskRun.from_terminal))).scalar_one()
