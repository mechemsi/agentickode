# Upgrading

## From v0.5.2 to 0.7.0

Projects, servers, instructions, secrets, runs, run logs and agent settings are kept. Workflow
templates and roles are not: their engine was removed in 0.6.0, which was never published on its own.
A test upgrades a v0.5.2 database with this data on every backend change
(`tests/upgrade/test_upgrade_path.py`).

### Runs on the local server are root now, unless you set a worker user

The local server, named `platform`, is the backend container. In v0.5.2 agents ran there as the user `coder` when no
worker user was set. In 0.7.0 they run as root:

- The agent can read the settings, keys and database of AgenticKode, and through the Docker socket of the
  compose file it can control the machine.
- Claude Code [refuses](https://code.claude.com/docs/en/permission-modes) `--dangerously-skip-permissions` as root,
  and `implement` runs use that flag. Those runs fail. `pr-review` runs do not use it.

To have a worker user again, follow
[these steps in the README](../README.md#runs-on-the-local-server-root-or-a-worker-user) after the upgrade, and
again whenever the backend container was made anew. If the server already names a worker user, its runs
stop until you did. The setup command always sets `coder`, so if yours has another name, add
`-H "Content-Type: application/json" -d '{"username":"NAME"}'` to it.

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

### The login, new in 0.7.0

Until now anyone who could reach AgenticKode could use it. Now it asks for a password.

| What changes | What to do |
|---|---|
| The UI, the API, the terminals and the MCP server need a login | Set `ADMIN_PASSWORD` in `.env` before the upgrade (at least 12 characters, AgenticKode does not start with a shorter one), or take the password from the log after it (below) |
| Scripts and the command line tool get 401 | Make a token in Settings > Access. Send it as `Authorization: Bearer TOKEN`, or set `AGENTICKODE_TOKEN` for the command line tool |
| Agents that already have the `agentickode` MCP server get 401 from it; the chat in the UI is not affected | Run `claude mcp remove agentickode` where the agent runs, and add it again with the token, see the README. Agents on workspace servers need `AGENTICKODE_TOKEN` in their environment |
| The ports 5173 and 8222 answer only on the same machine | To reach them from other machines, or from a proxy on another machine or in a container, set `BIND_ADDRESS=0.0.0.0`. This includes webhooks sent straight to port 8222 |
| Pages of other sites can no longer call the API | List their origins in `CORS_ORIGINS` |
| Webhooks without their secret are refused | Set the secret of every webhook you use in `.env` and enter the same value on the platform, see [Webhook Secrets](guides/09-webhook-setup.md) |
| `/api/health` tells strangers only `ok` or `degraded` | Send a token for the details |

Webhooks need no login, only their secret. Until it is set, issues and pull requests no longer start
runs; the startup log names the webhooks that are closed.

If a reverse proxy in front of AgenticKode changes the `Host` header, let it pass the original one, or
set `APP_BASE_URL` to the address in your browser. Add the proxy to `TRUSTED_PROXIES` too, as
`frontend,name-or-address`: wrong passwords are counted per address, and without it everyone behind the
proxy shares one count.

Wait until the log says `Application startup complete`, then run this to see the password that was made
for you:

```bash
docker compose -f docker-compose.dev.yml logs backend | grep "Admin password"
```

Did the log line get lost, or did you forget the password? Set `ADMIN_PASSWORD` in `.env` and run
`docker compose -f docker-compose.dev.yml up -d backend`. A `restart` is not enough, it keeps the old
settings. A new password ends every login and removes all API tokens; the log names them.

If AgenticKode already sits behind another login, `AUTH_DISABLED=true` switches this one off. It
then answers only to `localhost`, IP addresses, names without a dot, `APP_BASE_URL` and `CORS_ORIGINS`, for
webhooks too.

Terminals and agents that AgenticKode starts no longer see its own settings, such as `DATABASE_URL`,
`ENCRYPTION_KEY` or webhook secrets. The git tokens stay available to them.

With the login on, those agents can no longer run commands or open sessions on the local server through
AgenticKode, change servers or agents, or set the user, folder or workspace settings of a project. Do
that in the UI or with an API token. Other workspace servers work as before.

### Worker user passwords

Passwords you set for worker users were stored as plain text. The first start with an `ENCRYPTION_KEY`
encrypts them. With an empty key nothing is lost: they stay as they are, and a warning in the log at
every start names the servers. `.env.example` says how to make a key. Once set, keep it. Backup files
made before the upgrade still hold these passwords, so delete the ones you do not need.

### The worker user does all the work in project folders

Until now a run did part of its work as root, also on servers with a worker user: git, its hooks, deleting
folders and the Docker sandbox. Now the worker user does all of it, on the local (Platform) server and on
servers that AgenticKode reaches as root.

**Give a remote server that AgenticKode reaches as root a worker user too, if it has none.** A run may install
the agent for `coder` there but look for it as root. If root does not have it, an `implement` run now fails with exit
code 127. Use Re-Setup under Servers. For the local server, see
[above](#runs-on-the-local-server-are-root-now-unless-you-set-a-worker-user).

| What changes | What to do |
|---|---|
| The worker user has to exist | v0.5.2 filled in `coder` whenever you saved a server in the UI, the Platform server too. If that user was never set up, runs now stop with "cannot run as the worker user". Use Re-Setup under Servers, on the local server the steps in the README. Or edit the server and empty the field `worker user`: runs then work as the login user of that server, usually root, see [SECURITY.md](../SECURITY.md) |
| Git uses the keys of the worker user, not those of root | Nothing if the server was set up by AgenticKode, it copied the key. Otherwise the run stops and says so: enter a token for the project, or sync the worker user under Servers |
| Clones that hold files of root are handed over to the worker user by their next run | Nothing, unless the run stops and shows a `chown` command. It does that when the folder is reached through a link, something is mounted there or in it, or others can write to a folder above it. Look at the folder first, then run the command |
| Projects with a `local_path` are never handed over | Give the worker user write access to that folder |
| The worker user may not use Docker, so projects with a sandbox stop | Use a server without a worker user for them. You can add the user to the `docker` group yourself, but that makes it as powerful as root |
| Agents of the worker user on the local server no longer get the environment of the backend | Log them in as that user, or put their keys in its home folder. The git tokens stay available |

Stop sandboxes that still run before the upgrade: AgenticKode may no longer be allowed to.

### Flags of agents

The CLI flags on an agent's settings page did nothing in v0.5.2. Now every run uses them, so look
through the ones you saved. No shell reads them: leave out quotes, write paths in full instead of `~` or
`$HOME`, and use one entry per flag with its value. A flag without a value has an empty one.

### Platform crons

`PLATFORM_USER` is new since v0.5.2. When you set it, sessions that a cron starts run as that user, like
the terminals in the UI. Files that agents made as root before may not be writable for that user.

### Before you start

1. Let runs finish, or cancel them. A run that was pending, running or waiting for a trigger starts
   again from the beginning after the upgrade: the agent does the whole task again. Approve or reject
   every run that waits for approval first. After the upgrade, approving it or merging its pull request
   starts the whole task again too. Rejecting it still works.
2. Write down the prompts and triggers of the templates you wrote yourself.
3. Keep your `.env`. Stored tokens and secrets can only be read with the same `ENCRYPTION_KEY`.
   If it is empty, a new key is made at every start, so stored tokens do not survive a restart: have
   them ready to enter again.

### Steps

Run these in your clone, with the same compose files you start AgenticKode with. The commands name only
`docker-compose.dev.yml`. If you also use `docker-compose.fallback.yml`, or `make up` without Traefik, add
`-f docker-compose.fallback.yml` after it in every command, or the ports 5173 and 8222 are closed after it.

> **Do not rehearse this in a second clone on the same machine.** The volumes have fixed names, such as
> `agentickode-app_pgdata`, in every clone and with every project name. A second clone upgrades your real
> database, and the way back deletes your real Redis volume. Rehearse on another machine or Docker host.

First stop the app, keep the database running, and save it. AgenticKode stays off until the new version
is built, which can take 15 minutes or more. The backup holds everything in your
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

The start takes a little longer than the command. Repeat
`docker compose -f docker-compose.dev.yml logs backend` until it says `Application startup complete`: then
the upgrade is done. Log in with your `ADMIN_PASSWORD`. If you set none, show the one made for you:

```bash
docker compose -f docker-compose.dev.yml logs backend | grep "Admin password"
```

`already exists` errors in the postgres log at a start are harmless.

`make build` does the last step as well, and publishes the ports 5173 and 8222 when no Traefik runs.

Never add `-v` to `docker compose down`: it deletes the database.

### Going back

The old version cannot read the upgraded database. This loads the backup into a second database,
checks it, and only then puts it in place of the upgraded one. It stops at the first error, and until
the swap the upgraded database is not touched. The `038` it compares with is the schema of v0.5.2.

> **This deletes the volume `agentickode-app_redisdata` of this machine**, whichever clone you run it in.
> Run it only in the clone of the installation you want to take back.

v0.5.2 has no login, and with `docker-compose.fallback.yml` its ports are open to other machines again.

It deletes the Redis container and its volume because the Redis 7 of v0.5.2 cannot read what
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

Then wait until the backend log says `Application startup complete`. In the postgres log, `already exists`
errors are harmless at a start of v0.5.2, and so are `does not exist` errors about `agent_configs`,
`agent_prompt_overrides` and `agent_config_id`.

Worker user passwords are stored as plain text again after going back.

If it does not end with `Back on v0.5.2`, the message above says which step failed. Without a message it
was a check: the backup is incomplete or not from v0.5.2. A failed try can leave a database named
`agentickode_restore_` and the date behind; delete it with `dropdb`.

Anything done after the upgrade is missing from the old version. The upgraded database stays under its
new name, `agentickode_upgraded_` and the date, until you delete it with `dropdb`.
