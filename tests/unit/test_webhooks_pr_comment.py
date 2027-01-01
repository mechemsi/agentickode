# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Tests for POST /webhooks/github-pr-comment (PR comments that mention the agent)."""

import hashlib
import hmac
import json
import logging

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select

from backend.config import settings
from backend.models import ProjectConfig, TaskRun
from backend.worker.phases.finalization import _build_review_comment

URL = "/api/webhooks/github-pr-comment"
SECRET = "topsecret"


@pytest.fixture(autouse=True)
def _set_secret(monkeypatch):
    monkeypatch.setattr(settings, "github_webhook_secret", SECRET)


@pytest.fixture(autouse=True)
async def github_project(db_session):
    db_session.add(
        ProjectConfig(
            project_id="gh-proj",
            project_slug="gh-proj",
            repo_owner="myorg",
            repo_name="myrepo",
            default_branch="main",
            task_source="github",
            git_provider="github",
            workspace_path="/workspaces/myrepo",
        )
    )
    await db_session.commit()


def _payload(association="COLLABORATOR", user_type="User", body="@agentickode fix the typo"):
    return {
        "action": "created",
        "comment": {
            "id": 501,
            "body": body,
            "author_association": association,
            "user": {"login": "alice", "type": user_type},
        },
        "issue": {"number": 7, "title": "Add feature", "pull_request": {"url": "x"}},
        "repository": {"full_name": "myorg/myrepo"},
    }


async def _post(client: AsyncClient, payload: dict, signature: str | None = "") -> Response:
    """Post *payload*, signed correctly unless *signature* overrides it (None: no header)."""
    raw = json.dumps(payload).encode()
    if signature == "":
        signature = "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    headers = {"Content-Type": "application/json"}
    if signature is not None:
        headers["X-Hub-Signature-256"] = signature
    return await client.post(URL, content=raw, headers=headers)


async def _runs(db_session) -> list[TaskRun]:
    return list((await db_session.execute(select(TaskRun))).scalars().all())


class TestSignature:
    @pytest.mark.parametrize("signature", [None, "sha256=deadbeef"])
    async def test_missing_or_wrong_signature_is_rejected(self, client, db_session, signature):
        resp = await _post(client, _payload(), signature)
        assert resp.status_code == 401
        assert await _runs(db_session) == []

    async def test_signature_is_checked_before_the_body_is_parsed(self, client):
        resp = await client.post(URL, content=b"{not json")
        assert resp.status_code == 401

    async def test_refused_and_logged_when_no_secret_is_configured(
        self, client, db_session, monkeypatch, caplog
    ):
        monkeypatch.setattr(settings, "github_webhook_secret", "")
        with caplog.at_level(logging.ERROR, logger="agentickode.webhooks"):
            resp = await _post(client, _payload())
        assert resp.status_code == 503
        assert "GITHUB_WEBHOOK_SECRET" in caplog.text
        assert await _runs(db_session) == []


class TestCommenter:
    @pytest.mark.parametrize("association", ["OWNER", "MEMBER", "COLLABORATOR"])
    async def test_trusted_commenter_starts_a_run(self, client, db_session, association):
        resp = await _post(client, _payload(association))
        assert resp.status_code == 200
        assert resp.json()["status"] == "accepted"
        [run] = await _runs(db_session)
        assert run.task_id == "pr-comment-7-501"
        assert "fix the typo" in run.title

    @pytest.mark.parametrize(
        "association", ["CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER", "NONE", "", None]
    )
    async def test_outsider_is_ignored(self, client, db_session, association):
        resp = await _post(client, _payload(association))
        assert resp.json() == {"status": "ignored", "reason": "commenter_not_allowed"}
        assert await _runs(db_session) == []

    async def test_bot_is_ignored(self, client, db_session):
        resp = await _post(client, _payload(user_type="Bot"))
        assert resp.json() == {"status": "ignored", "reason": "bot_comment"}
        assert await _runs(db_session) == []

    @pytest.mark.parametrize(
        "body",
        [
            _build_review_comment({"approved": False, "summary": "@agentickode do more"}),
            "**AgenticKode Run #3** \u2014 DONE\n@agentickode",
        ],
    )
    async def test_own_comment_is_ignored(self, client, db_session, body):
        assert "@agentickode" in body
        resp = await _post(client, _payload("OWNER", body=body))
        assert resp.json() == {"status": "ignored", "reason": "own_comment"}
        assert await _runs(db_session) == []
