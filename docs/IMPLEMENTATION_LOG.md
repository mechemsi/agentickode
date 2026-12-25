# Implementation Log

Persistent record of what was built, when, and by whom.

---

## 2026-12-25 - Login with one admin password, and API tokens

- `backend/api/auth_gate.py` - ASGI middleware in front of every route, WebSocket and the MCP app;
  what stays open is listed in `backend/services/auth/access.py`
- `backend/services/auth/` - password hashing, first password at startup, login limit, and the token
  AgenticKode uses for its own API (made in `docker-entrypoint.sh`)
- `backend/api/auth.py`, `backend/models/auth.py`, migration 045 - sessions and API tokens
- Frontend: `AuthGate`, `Login`, and Settings > Access
- Known limits: an open terminal or stream stays connected after a logout; the login limit and the
  internal token expect one backend process

## 2026-06-05 — Remove the roles abstraction (v0.5.2+)

**Commits**: `323480a` (backend), `c9d108a` (frontend + drop migration)
**Tests**: 1325 backend passing; 282 frontend passing
**Files**: ~80 changed (~3200 lines net removed)

Replaced the role → RoleAssignment → agent indirection with direct agent selection. A
workflow step names an `agent`; otherwise the per-project default (`ProjectConfig.default_agent`)
or global default (`AgentSettings.is_default`, seeded claude) runs.

- `backend/services/agent_resolver.py` — new `AgentResolver.resolve_agent` (builds adapter from AgentSettings)
- All worker phases/steps migrated off `role_resolver`; `get_phase_role`→`get_phase_agent`;
  `phase_uses_agent` keys off `default_agent_mode`; prompts from fallbacks + `AgentSettings.minimal_mode`
- Deleted RoleResolver, RoleAssignment/RoleConfig/RolePromptOverride models, role APIs/repos/schemas/seed,
  frontend Roles page + role API clients; added a per-step Agent picker
- Migrations 039 (add `is_default`/`minimal_mode`/`default_agent`, seed claude) + 040 (drop role tables, irreversible)
- ADR: `claudedocs/decisions/008-direct-agent-selection.md`
- Executed in 5 verified phases; mapping + deletions run via multi-agent fan-out with the suites as the gate

## 2026-06-05 — Webhook-less PR-review polling + label flip (v0.5.2+)

**Commit**: `1c35773`
**Tests**: 15 added, 1397 total passing
**Files**: 15 changed (5 new)

Outbound polling so PR reviews work on a local server with no public webhook domain.
The `IssuePollerScheduler` now also scans open PRs labelled `ai-review`/`ai-reviewed`
and launches a review run; the PR head commit SHA on the run is the dedup key
(review once per SHA, re-review on new commits), and finalization flips the label to
`ai-reviewed` as a visible marker.

- `backend/services/git/{protocol,github,gitea,gitlab,bitbucket}.py` — `list_pull_requests`,
  `add_label`, `remove_label` (Gitea resolves label name→id with pagination; Bitbucket label no-op)
- `backend/services/task_source_polling/pr_review_poller.py` — `poll_pr_reviews` (SHA dedup, in-flight guard, git_connections token resolution)
- `backend/worker/issue_poller_scheduler.py` — `_poll_project` also runs the PR poll for git projects
- `backend/worker/phases/finalization.py` — `_flip_review_label` (best-effort)
- `backend/api/_pr_webhook_helpers.py` — `build_pr_review_run` stores `pr_head_sha`
- Docs: `claudedocs/{plans,implementations}/2026-06-05-pr-review-poller.md`
- Reviewed via adversarial multi-agent pass (2 fixed: token mismatch, Gitea pagination)

---

## 2026-06-05 — PR-triggered AI code review (v0.5.2+)

**Commit**: `5b0a1a2`
**Tests**: 17 added, 1380 total passing
**Files**: 17 changed (9 new)

Reconnected the disconnected PR-review flow. A PR labelled `ai-review`
(GitHub/Gitea `pull_request` events) or a CI call to `POST /api/webhooks/pr-review`
now launches a single-pass review run (`pr_fetch → reviewing → finalization`) that
fetches the PR diff and posts the AI review as a PR comment.

- `backend/services/webhook_security.py` — `verify_hmac_sha256` + `verify_shared_secret` (constant-time)
- `backend/api/_pr_webhook_helpers.py` — `read_verified_body` / `build_pr_review_run` / `handle_pr_event` (HMAC, label-gating via TriggerMatcher, in-flight dedupe, project_id fallback)
- `backend/api/webhooks_pr.py` — `github-pr` / `gitea-pr` routes + CI `pr-review` route (optional `X-CI-Token`)
- `backend/seed/workflow_templates.py` — restored `pr-review` template; un-deprecated; re-sync stale system rows
- `backend/worker/pipeline.py` — PR-review runs use their template even on autonomous projects; fail loudly if unresolvable
- `backend/worker/phases/finalization.py` — comment-mode posts review, skips push + workspace cleanup
- `backend/worker/phases/pr_fetch.py` — parse changed-file list into the reviewer prompt
- Config: `github_webhook_secret`, `gitea_webhook_secret`, `ci_trigger_secret`
- Docs: `claudedocs/plans/` + `claudedocs/implementations/2026-06-05-pr-review-trigger.md`
- Reviewed via adversarial multi-agent pass (14 findings confirmed/fixed, 3 dismissed)

## 2026-03-28 — Autonomous Platform Integrations (v0.3.0+)

**Commit**: `8014f0f`
**Tests**: 69 added, 1147 total passing
**Files**: 57 changed (56 new, 4143 lines added)

### Phase 0: Run Factory Extraction
- Extracted `_create_task_run()` from `backend/api/webhooks.py` into shared `backend/services/run_factory.py`
- All webhook handlers and new sources reuse this factory

### Phase 1: Cron/Heartbeat Agent Scheduler
- `backend/worker/scheduler.py` — `TaskScheduler` polls `scheduled_tasks` table every 30s, dispatches due tasks as `TaskRun` rows
- `backend/services/cron_parser.py` — Validate, compute next occurrence, human-readable cron descriptions (wraps `croniter`)
- `backend/api/scheduled_tasks.py` — CRUD endpoints + manual trigger
- `backend/repositories/scheduled_task_repo.py` — `list_due()` with `FOR UPDATE SKIP LOCKED`
- `backend/mcp/tools/scheduling.py` — 4 MCP tools: list, create, update, trigger
- Dependency added: `croniter>=3.0.0`

### Phase 2: Event-Driven Auto-Dispatch Rules Engine
- `backend/models/automation_rules.py` — `AutomationRule` model with event_source, event_filter (JSONB), action_type, cooldown
- `backend/services/rules_engine.py` — `RulesEngine` matches events against rules, executes `create_run` actions
- `backend/services/rules_dispatcher.py` — `RulesDispatcher` subscribes to broadcaster global events
- `backend/api/automation_rules.py` — CRUD endpoints
- `backend/mcp/tools/automation.py` — 3 MCP tools: list, create, update
- Migration: `031_add_automation_rules.py`

### Phase 3: Monitoring Webhooks (Sentry/Datadog/Grafana/PagerDuty)
- `backend/api/webhooks_monitoring.py` — 4 webhook endpoints with deduplication
- `backend/services/monitoring/payload_parsers.py` — Provider-specific payload parsers into unified `MonitoringEvent`
- `backend/services/monitoring/severity.py` — Severity threshold comparison
- `backend/api/monitoring_rules.py` — CRUD for monitoring rules
- Migration: `032_monitoring_rule_enhancements.py` (dedup columns)

### Phase 4: Bidirectional Task Management
- `backend/services/task_management/protocol.py` — `TaskManager` protocol (update_status, add_comment, create_issue)
- `backend/services/task_management/github_manager.py` — Label-based status sync + issue creation
- `backend/services/task_management/plane_manager.py` — State group transitions via Plane API
- `backend/services/task_management/linear_manager.py` — GraphQL API with agent session tracking
- `backend/services/task_management/status_sync.py` — `StatusSyncer` listens to run events, updates external trackers
- `backend/api/webhooks_linear.py` — Linear issue webhook handler
- `backend/api/webhooks_pr_comment.py` — `@agentickode` PR comment → auto-response run
- Config: `linear_api_key`, `linear_webhook_secret`, `plane_api_url`, `plane_api_key`

### Phase 5: Bidirectional Messaging + Remote Agent Relay
- `backend/services/messaging/command_parser.py` — Parse "run myproject fix bug" → structured `Command`
- `backend/services/messaging/command_executor.py` — Execute commands using platform services
- `backend/services/messaging/agent_relay.py` — Bridge Slack/Discord ↔ running agents via tmux send-keys + capture-pane
- `backend/api/webhooks_slack.py` — Slack Events API + slash commands with signature verification
- `backend/api/webhooks_discord.py` — Discord Interactions endpoint
- Config: `slack_signing_secret`, `slack_bot_token`, `discord_public_key`, `discord_bot_token`

### Phase 6: Org-Level Memory + Obsidian Integration
- `backend/services/memory/org_memory.py` — `OrgMemoryService` stores/queries cross-project knowledge in ChromaDB `org_memory` collection
- `backend/services/memory/learning_extractor.py` — Extracts learnings from review results, test failures, planning decisions
- `backend/services/memory/obsidian_sync.py` — Read/write Obsidian vaults via Local REST API plugin
- `backend/api/memory.py` — Store, query, sync endpoints
- `backend/mcp/tools/memory.py` — 3 MCP tools: query_org_memory, store_knowledge, sync_obsidian_vault
- `backend/worker/phases/_memory_hook.py` — Post-pipeline hook for automatic learning extraction

### Background Services Added to Lifespan
- `TaskScheduler` — polls scheduled tasks
- `RulesDispatcher` — evaluates automation rules on events
- `StatusSyncer` — syncs run status to external task trackers
