# Upgrading

## From v0.5.2 to 0.7.0

Projects, servers, instructions, secrets, runs, run logs and agent settings are kept. Workflow
templates and roles are not: their engine was removed in 0.6.0, which was never published on its own.
A test upgrades a v0.5.2 database with this data on every backend change
(`tests/upgrade/test_upgrade_path.py`).

### What is gone after the upgrade

| Removed | What replaces it |
|---|---|
| Workflow templates, their steps and their triggers | Every run is one agent call with a [flow prompt](../claudedocs/decisions/009-flow-prompts.md). Two come built in: `implement` and `pr-review` |
| The step history of old runs (the runs, their logs and agent calls stay) | Nothing |
| Roles and their prompts | The agent is chosen on the run, on the flow prompt, or as the project's default |
| Comparison mode | Nothing |

A label or event that started one of your own templates no longer picks different instructions. The
issue webhooks still start a run for issues labelled `ai-task`, now always with `implement` unless a
flow prompt has a matching trigger. There is no page for editing flow prompts yet.

Migrations 040 and 044 delete this data and cannot be undone. The backup below is the only way back.

### Before you start

1. Let runs finish, or cancel them. A run that was pending, running or waiting for a trigger starts
   again from the beginning after the upgrade: the agent does the whole task again. Approve or reject
   every run that waits for approval first. After the upgrade, approving it or merging its pull request
   starts the whole task again too.
2. Write down the prompts and triggers of the templates you wrote yourself.
3. Keep your `.env`. Stored tokens and secrets can only be read with the same `ENCRYPTION_KEY`.

### Steps

Run these in your clone, with the same compose file you start AgenticKode with
(`docker-compose.dev.yml` in the README's quick start).

```bash
# 1. Stop the app, keep the database running, and save it
docker compose -f docker-compose.dev.yml stop backend frontend
docker compose -f docker-compose.dev.yml exec -T postgres pg_dump -U agentickode agentickode > agentickode-v0.5.2.sql
tail -n 5 agentickode-v0.5.2.sql   # must say "PostgreSQL database dump complete"

# 2. Get the new version
git fetch --tags origin
git checkout v0.7.0

# 3. Rebuild and start; the backend migrates the database before it starts
docker compose -f docker-compose.dev.yml up -d --build
docker compose -f docker-compose.dev.yml logs backend
```

`make build` does step 3 as well, and publishes the ports 5173 and 8222 when no Traefik runs.

Never add `-v` to `docker compose down`: it deletes the database.

### Going back

The old version cannot read the upgraded database, so load the backup into an empty one:

```bash
docker compose -f docker-compose.dev.yml stop backend frontend
docker compose -f docker-compose.dev.yml exec postgres dropdb -U agentickode --force agentickode
docker compose -f docker-compose.dev.yml exec postgres createdb -U agentickode agentickode
docker compose -f docker-compose.dev.yml exec -T postgres psql -U agentickode -v ON_ERROR_STOP=1 agentickode < agentickode-v0.5.2.sql
git checkout v0.5.2
docker compose -f docker-compose.dev.yml up -d --build
```

Anything done after the upgrade is lost this way.
