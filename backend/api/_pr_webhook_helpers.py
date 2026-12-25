# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Shared helpers for the webhook + CI trigger endpoints."""

import json
import logging

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import ProjectConfig, TaskRun
from backend.repositories.project_config_repo import ProjectConfigRepository
from backend.services.run_factory import create_task_run
from backend.services.webhook_providers import WebhookCheck
from backend.services.webhook_security import verify_hmac_sha256

logger = logging.getLogger("agentickode.webhooks")

# PR actions worth reviewing (others — e.g. closed/assigned — are ignored).
GITHUB_PR_ACTIONS = {"opened", "synchronize", "reopened", "labeled", "ready_for_review"}
GITEA_PR_ACTIONS = {"opened", "synchronized", "reopened", "label_updated"}

# Statuses for which a review is still in-flight (used to dedupe rapid PR events).
_ACTIVE_RUN_STATUSES = ("pending", "running")


async def read_verified_body(
    request: Request, secret: str, signature_header: str, *, required_setting: str = ""
) -> dict:
    """Read the raw body, verifying the HMAC signature when a secret is set.

    With *required_setting* (the env variable that holds the secret) the request
    is refused when no secret is configured, instead of being accepted unsigned.
    """
    if required_setting:
        _require_secret(request, secret, required_setting)
    raw = await request.body()
    if secret and not verify_hmac_sha256(secret, raw, request.headers.get(signature_header)):
        raise HTTPException(status_code=401, detail="invalid webhook signature")
    return parse_json_body(raw)


async def read_checked_body(
    request: Request, secret: str, setting: str, check: WebhookCheck
) -> dict:
    """Read the raw body once *check* accepts the request.

    Refuses every request while *setting* (the env variable that holds the
    secret) is empty.
    """
    _require_secret(request, secret, setting)
    raw = await request.body()
    if not check(secret, raw, request.headers):
        raise HTTPException(status_code=401, detail="invalid webhook signature")
    return parse_json_body(raw)


def _require_secret(request: Request, secret: str, setting: str) -> None:
    if not secret:
        logger.error("Refused %s: set %s to enable it", request.url.path, setting)
        raise HTTPException(status_code=503, detail="webhook secret is not configured")


def parse_json_body(raw: bytes) -> dict:
    """Parse an already verified raw body; malformed JSON is a 400."""
    try:
        return json.loads(raw or b"{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="invalid JSON body") from exc


async def _active_review_exists(db: AsyncSession, project_id: str, task_id: str) -> bool:
    """True if a review run for this project + PR is already pending/running."""
    result = await db.execute(
        select(TaskRun.id).where(
            TaskRun.project_id == project_id,
            TaskRun.task_id == task_id,
            TaskRun.status.in_(_ACTIVE_RUN_STATUSES),
        )
    )
    return result.scalar_one_or_none() is not None


def build_pr_review_run(
    project: ProjectConfig,
    *,
    task_source: str,
    pr_number: int,
    pr_title: str,
    pr_body: str,
    pr_head_branch: str,
    pr_url: str,
    repo_full_name: str,
    labels: list[str],
    pr_head_sha: str = "",
    flow_prompt_id: int | None = None,
) -> TaskRun:
    """Create a single-pass, comment-mode PR-review run (ADR-009 flow prompt).

    Bound to the ``pr_review`` flow prompt when ``flow_prompt_id`` is provided;
    otherwise the dispatcher resolves it from the run's ``review_mode`` meta.
    """
    run = create_task_run(
        task_id=f"pr-{pr_number}",
        project=project,
        title=f"Review PR #{pr_number}: {pr_title}",
        description=pr_body or "",
        task_source=task_source,
        task_source_meta={
            "pr_url": pr_url,
            "pr_number": pr_number,
            "pr_title": pr_title,
            "pr_head_branch": pr_head_branch,
            "pr_head_sha": pr_head_sha,
            "repo_full_name": repo_full_name,
            "labels": labels,
            "review_mode": "comment",
        },
        use_claude=False,
        flow_prompt_id=flow_prompt_id,
    )
    run.max_retries = 0  # single-pass review — never auto-fix an un-checked-out workspace
    return run


async def resolve_pr_review_flow_prompt_id(db) -> int | None:
    """The ``pr_review`` flow prompt id, or None when it isn't seeded.

    ADR-009: PR-review always runs the single-agent-call flow path. None is a
    safe fallback — the dispatcher resolves the flow from the run's
    ``review_mode`` meta.
    """
    from backend.repositories.flow_prompt_repo import FlowPromptRepository

    flow = await FlowPromptRepository(db).get_by_flow_type("pr_review")
    return int(flow.id) if flow else None


async def handle_pr_event(
    request: Request,
    db: AsyncSession,
    repo: ProjectConfigRepository,
    *,
    source: str,
    allowed_actions: set[str],
    secret: str,
    signature_header: str,
) -> dict:
    """Parse a provider ``pull_request`` event and launch a review when matched."""
    body = await read_verified_body(request, secret, signature_header)
    action = body.get("action", "")
    if action not in allowed_actions:
        return {"status": "ignored", "reason": f"action_{action}"}

    pr = body.get("pull_request", {})
    repo_full_name = body.get("repository", {}).get("full_name", "")
    owner, name = repo_full_name.split("/", 1) if "/" in repo_full_name else ("", repo_full_name)

    project = await repo.get_by_git_repo(source, owner, name)
    if not project:
        project = await repo.get_by_id(repo_full_name)  # parity with issue webhook
    if not project:
        logger.warning("No project config for %s", repo_full_name)
        return {"status": "ignored", "reason": "unknown_project"}

    label_names = [lbl.get("name", "") for lbl in pr.get("labels", [])]
    # PR-review is opt-in via the ``ai-review`` label (ADR-009: the run dispatches
    # to the pr_review flow prompt).
    if "ai-review" not in label_names:
        return {"status": "ignored", "reason": "no_ai_review_label"}

    pr_number = pr.get("number", 0)
    if await _active_review_exists(db, project.project_id, f"pr-{pr_number}"):
        logger.info("Review already in-flight for %s PR #%s — skipping", source, pr_number)
        return {"status": "ignored", "reason": "review_in_progress"}

    run = build_pr_review_run(
        project,
        task_source=source,
        pr_number=pr_number,
        pr_title=pr.get("title", ""),
        pr_body=pr.get("body", "") or "",
        pr_head_branch=pr.get("head", {}).get("ref", ""),
        pr_url=pr.get("html_url", ""),
        repo_full_name=repo_full_name,
        labels=label_names,
        flow_prompt_id=await resolve_pr_review_flow_prompt_id(db),
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)

    logger.info("Created run #%d from %s PR webhook: %s", run.id, source, run.title)
    return {"status": "accepted", "run_id": run.id}
