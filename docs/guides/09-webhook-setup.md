# Chapter 9: Webhook Setup

This guide explains how to manually configure webhooks so that issues (and optionally pull requests) from your git provider trigger AgenticKode task runs.

## Prerequisites

1. A running AgenticKode instance reachable from the internet (or your git provider's network)
2. A project already created in AgenticKode with the correct `git_provider` and `repo_owner`/`repo_name`
3. Admin access to the repository in your git provider

## How It Works

When an issue is created or labeled with **`ai-task`**, the git provider sends a webhook payload to AgenticKode. AgenticKode matches the repo to a project config, creates a `task_run`, and the worker pipeline picks it up.

Adding the **`use-claude`** label alongside `ai-task` tells AgenticKode to use the Claude API instead of the default coding agent.

## Endpoint Reference

| Endpoint | Provider | Trigger |
|---|---|---|
| `POST /api/webhooks/github` | GitHub | Issue created/labeled with `ai-task` |
| `POST /api/webhooks/gitlab` | GitLab | Issue opened/updated with `ai-task` label |
| `POST /api/webhooks/gitea` | Gitea | Issue created/labeled with `ai-task` |
| `POST /api/webhooks/plane` | Plane | Issue event with `ai-task` label |
| `POST /api/webhooks/github-pr` | GitHub | PR opened/synchronized (auto-review) |
| `POST /api/webhooks/github-pr-comment` | GitHub | `@agentickode` comment on a PR (needs `GITHUB_WEBHOOK_SECRET`) |
| `POST /api/webhooks/gitea-pr` | Gitea | PR opened/synchronized (auto-review) |
| `POST /api/webhooks/linear` | Linear | Issue created/updated with `ai-task` label |
| `POST /api/webhooks/discord` | Discord | Slash command |
| `POST /api/webhooks/notion` | Notion | Database page with the `ai-task` tag |
| `POST /api/webhooks/sentry` | Sentry | Alert that matches a monitoring rule |
| `POST /api/webhooks/datadog` | Datadog | Alert that matches a monitoring rule |
| `POST /api/webhooks/grafana` | Grafana | Alert that matches a monitoring rule |
| `POST /api/webhooks/pagerduty` | PagerDuty | Alert that matches a monitoring rule |

## Webhook Secrets

Set the secret in `.env`, recreate the backend container and enter the same value on the platform. Once a setting has a value, every endpoint in its row answers 401 to requests that do not carry it or are not signed with it, so update all webhooks of that platform together.

### Required

These endpoints are off (503) until the setting has a value.

| Setting | Endpoint | Where to find or enter it |
|---|---|---|
| `GITHUB_WEBHOOK_SECRET` | `github-pr-comment` | **Secret** in the GitHub webhook |
| `GITLAB_WEBHOOK_SECRET` | `gitlab` | **Signing token** (`whsec_...`, GitLab 19.1 and later, preferred) or **Secret token** in the GitLab webhook |
| `PLANE_WEBHOOK_SECRET` | `plane` | Secret key of the Plane webhook (`plane_wh_...`) |
| `NOTION_WEBHOOK_SECRET` | `notion` | Choose a value and add it to the automation's **Send webhook** action as the custom header `X-AgenticKode-Token` |
| `SENTRY_WEBHOOK_SECRET` | `sentry` | Client Secret of the Sentry integration that sends the webhook |
| `DATADOG_WEBHOOK_SECRET` | `datadog` | Choose a value and add it to the Datadog webhook's custom headers: `{"X-AgenticKode-Token": "<value>"}` |
| `GRAFANA_WEBHOOK_SECRET` | `grafana` | **HMAC signature** > **Secret** of the webhook contact point. Keep the default header; set **Timestamp header** to `X-Grafana-Alerting-Timestamp` |
| `PAGERDUTY_WEBHOOK_SECRET` | `pagerduty` | Signing secret shown when the PagerDuty webhook subscription is created |

Generate a value you choose yourself with `openssl rand -hex 32`.

### Needed unless the sender has an API token

Without a value these endpoints answer 401 to requests that carry no API token. Platforms cannot send
one, so set the value; a script or CI job calling `pr-review` can use either.

| Setting | Endpoints | Where to find or enter it |
|---|---|---|
| `GITHUB_WEBHOOK_SECRET` | `github`, `github-pr` | **Secret** in the GitHub webhook |
| `GITEA_WEBHOOK_SECRET` | `gitea`, `gitea-pr` | **Secret** in the Gitea webhook |
| `LINEAR_WEBHOOK_SECRET` | `linear` | Signing secret on the Linear webhook page |
| `DISCORD_PUBLIC_KEY` | `discord` | Public key of the application in the Discord Developer Portal |
| `SLACK_SIGNING_SECRET` | `slack` | Signing secret of the Slack app (a wrong signature gets 403 instead of 401) |
| `CI_TRIGGER_SECRET` | `pr-review` | Choose a value and send it as the `X-CI-Token` header |

### Good to know

- At startup the backend logs one warning that names the endpoints of the second table whose setting is empty, and one line that names those of the first.
- Discord, Linear, GitLab (signing token) and Grafana (with the timestamp header) sign the time of sending. Requests older than 5 minutes, for Linear 1 minute, get 401, so keep the server clock in sync.
- Sentry documents a signature for integration webhooks only. If you use the older per-project webhook plugin, switch to an internal integration.

---

## GitHub

### Step 1: Create the `ai-task` label

1. Go to your repository on GitHub
2. Navigate to **Issues** > **Labels**
3. Click **New label**
4. Name: `ai-task`, pick a color, click **Create label**
5. (Optional) Create a `use-claude` label if you want the Claude API option

### Step 2: Add the issue webhook

1. Go to **Settings** > **Webhooks** > **Add webhook**
2. Configure:
   - **Payload URL**: `https://<your-agentickode-host>/api/webhooks/github`
   - **Content type**: `application/json`
   - **Secret**: the value of `GITHUB_WEBHOOK_SECRET` (required, without it the webhook is refused)
   - **Which events?**: Select **Let me select individual events**, then check **Issues**
   - Click **Add webhook**

### Step 3 (Optional): Add the PR review webhook

To enable automatic PR reviews:

1. Add another webhook with:
   - **Payload URL**: `https://<your-agentickode-host>/api/webhooks/github-pr`
   - **Content type**: `application/json`
   - **Secret**: the value of `GITHUB_WEBHOOK_SECRET` (required, without it the webhook is refused)
   - **Events**: Select **Pull requests**
   - Click **Add webhook**

### Step 4 (Optional): Start a run from a PR comment

A comment on a pull request that mentions `@agentickode` starts a run with the comment as the instruction.

1. Generate a secret (`openssl rand -hex 32`), set it as `GITHUB_WEBHOOK_SECRET` in `.env` and recreate the backend container
2. Add another webhook with:
   - **Payload URL**: `https://<your-agentickode-host>/api/webhooks/github-pr-comment`
   - **Content type**: `application/json`
   - **Secret**: the same value
   - **Events**: Select **Issue comments**
   - Click **Add webhook**

`GITHUB_WEBHOOK_SECRET` is one value for all GitHub webhooks: once it is set, `github` and `github-pr` check it too, so enter it there as well.

Only comments by the repository owner, organization members and collaborators (GitHub's `author_association`) start a run. Bots and AgenticKode's own comments are ignored.

### Usage

1. Create an issue in your repository
2. Add the `ai-task` label to the issue
3. AgenticKode will pick it up and start the worker pipeline

---

## GitLab

### Step 1: Create the `ai-task` label

1. Go to your project on GitLab
2. Navigate to **Manage** > **Labels**
3. Click **New label**
4. Title: `ai-task`, pick a color, click **Create label**
5. (Optional) Create a `use-claude` label

### Step 2: Add the webhook

1. Go to **Settings** > **Webhooks**
2. Click **Add new webhook**
3. Configure:
   - **URL**: `https://<your-agentickode-host>/api/webhooks/gitlab`
   - **Signing token** or **Secret token**: the value of `GITLAB_WEBHOOK_SECRET` (required)
   - **Trigger**: Check **Issues events**
   - Click **Add webhook**

### Usage

1. Create an issue in your GitLab project
2. Add the `ai-task` label
3. AgenticKode receives the webhook when the issue is opened or updated with the label

> **Note**: GitLab uses `object_kind: "issue"` and `labels[].title` (not `name`). AgenticKode handles this automatically.

---

## Gitea

### Step 1: Create the `ai-task` label

1. Go to your repository on Gitea
2. Navigate to **Issues** > **Labels**
3. Click **Create Label**
4. Name: `ai-task`, pick a color, click **Create Label**
5. (Optional) Create a `use-claude` label

### Step 2: Add the issue webhook

1. Go to **Settings** > **Webhooks** > **Add Webhook** > **Gitea**
2. Configure:
   - **Target URL**: `https://<your-agentickode-host>/api/webhooks/gitea`
   - **HTTP Method**: POST
   - **Content type**: `application/json`
   - **Secret**: the value of `GITEA_WEBHOOK_SECRET` (required, without it the webhook is refused)
   - **Trigger On**: Select **Custom Events**, then check **Issues**
   - Click **Add Webhook**

### Step 3 (Optional): Add the PR review webhook

1. Add another webhook with:
   - **Target URL**: `https://<your-agentickode-host>/api/webhooks/gitea-pr`
   - **Secret**: the value of `GITEA_WEBHOOK_SECRET` (required, without it the webhook is refused)
   - **Trigger On**: Custom Events > **Pull Request**
   - Click **Add Webhook**

### Usage

1. Create an issue in your Gitea repository
2. Add the `ai-task` label
3. AgenticKode picks it up automatically

---

## Plane

### Step 1: Create the `ai-task` label

1. Go to your Plane workspace
2. Navigate to **Settings** > **Labels**
3. Create a label named `ai-task`
4. (Optional) Create a `use-claude` label

### Step 2: Configure the webhook

1. Go to **Settings** > **Webhooks**
2. Click **Create webhook**
3. Configure:
   - **URL**: `https://<your-agentickode-host>/api/webhooks/plane`
   - **Events**: Select issue events
4. Save the webhook and set its secret key as `PLANE_WEBHOOK_SECRET` in `.env` (required)

### Usage

1. Create an issue in Plane
2. Add the `ai-task` label
3. AgenticKode matches the issue's `project` ID to the `project_id` in your AgenticKode project config

> **Important**: For Plane, the `project_id` in your AgenticKode project config must match the Plane project UUID.

---

## Plain (API-Only) Task Source

Projects configured with `task_source: "plain"` do not use webhooks. Tasks are created directly via the AgenticKode API:

```bash
POST /api/runs
{
  "task_id": "my-task-1",
  "project_id": "your-project-id",
  "title": "Implement feature X",
  "description": "Detailed description of what to build..."
}
```

---

## Troubleshooting

### Webhook not triggering

- Verify the webhook URL is reachable from your git provider's network
- Check the webhook delivery log in your provider's settings (GitHub/GitLab/Gitea all show recent deliveries)
- Ensure the `ai-task` label is spelled exactly right (case-sensitive)
- Confirm the issue event type is selected (not just push events)

### Webhook answers 401 or 503

- `401`: the secret on the platform is blank or differs from the setting (see [Webhook Secrets](#webhook-secrets))
- `503`: the required setting is empty, so the endpoint is off. The backend log names the setting
- `401` from Discord, Linear, GitLab or Grafana with the right secret: check the server clock

### Issue ignored with `unknown_project`

- AgenticKode matches by `git_provider` + `repo_owner` + `repo_name`
- Verify your project config has the correct values (check via `GET /api/projects`)
- For Plane, the `project_id` must match the Plane project UUID exactly

### Issue ignored with `not_ai_task`

- The issue must have the `ai-task` label applied
- For GitHub/Gitea: label must be in `issue.labels[].name`
- For GitLab: label must be in `labels[].title`
- For Plane: label must be in `data.labels[].name`
