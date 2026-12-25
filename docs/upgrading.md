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
   If it is empty, a new key is made at every start, so stored tokens do not survive a restart: have
   them ready to enter again.

### Steps

Run these in your clone, with the same compose file you start AgenticKode with
(`docker-compose.dev.yml` in the README's quick start).

First stop the app, keep the database running, and save it. The backup holds everything in your
database, so it goes outside the clone, into a file only you can read:

```bash
(
  set -e
  umask 077
  mkdir -p ~/agentickode-backups
  backup=$(mktemp ~/agentickode-backups/before-0.7.0-$(date +%Y%m%d-%H%M%S)-XXXXXX)
  docker compose -f docker-compose.dev.yml stop backend frontend
  docker compose -f docker-compose.dev.yml exec -T postgres pg_dump -U agentickode agentickode > "$backup"
  tail -n 5 "$backup" | grep -q "PostgreSQL database dump complete"
  echo "Saved: $backup"
)
```

Go on only if the last line says `Saved:`, and note the file name. Every try writes a new file. If you
try the upgrade again later, keep the first one: it is the one from before the upgrade.

Then get the new version, rebuild and start. The backend migrates the database before it starts:

```bash
git fetch --tags origin
git checkout v0.7.0
docker compose -f docker-compose.dev.yml up -d --build
docker compose -f docker-compose.dev.yml logs backend
```

`make build` does the last step as well, and publishes the ports 5173 and 8222 when no Traefik runs.

Never add `-v` to `docker compose down`: it deletes the database.

### Going back

The old version cannot read the upgraded database. This loads the backup into a second database,
checks it, and only then puts it in place of the upgraded one. It stops at the first error, and until
the swap the upgraded database is not touched. The `038` it compares with is the schema of v0.5.2.

It also deletes the Redis container and its volume, because the Redis 7 of v0.5.2 cannot read what
Redis 8 wrote. AgenticKode keeps only the list of active runs per server there, which it rebuilds.

Put in the file name you noted:

```bash
(
  set -e
  backup=~/agentickode-backups/before-0.7.0-DATE-TIME-XXXXXX
  restore=agentickode_restore_$(date +%Y%m%d_%H%M%S)
  database() { docker compose -f docker-compose.dev.yml exec -T postgres "$@"; }

  tail -n 5 "$backup" | grep -q "PostgreSQL database dump complete"
  docker compose -f docker-compose.dev.yml stop backend frontend

  database createdb -U agentickode "$restore"
  database psql -U agentickode -q -v ON_ERROR_STOP=1 "$restore" < "$backup"
  test "$(database psql -U agentickode -Atc 'SELECT version_num FROM alembic_version' "$restore")" = 038

  database psql -U agentickode -v ON_ERROR_STOP=1 --single-transaction \
    -c "ALTER DATABASE agentickode RENAME TO agentickode_upgraded_$(date +%Y%m%d_%H%M%S)" \
    -c "ALTER DATABASE $restore RENAME TO agentickode" postgres

  docker compose -f docker-compose.dev.yml rm --stop --force redis
  docker volume rm --force agentickode-app_redisdata
  git checkout v0.5.2
  docker compose -f docker-compose.dev.yml up -d --build
  echo "Back on v0.5.2"
)
```

If it does not end with `Back on v0.5.2`, the message above says which step failed. Without a message it
was a check: the backup is incomplete or not from v0.5.2. A failed try can leave a database named
`agentickode_restore_` and the date behind; delete it with `dropdb`.

Anything done after the upgrade is missing from the old version. The upgraded database stays under its
new name, `agentickode_upgraded_` and the date, until you delete it with `dropdb`.
