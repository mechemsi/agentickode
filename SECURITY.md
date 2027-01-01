# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in AgenticKode, please report it responsibly.

**Do not open a public GitHub issue for security vulnerabilities.**

Instead, please email: **info@mechemsi.com**

Include:
- Description of the vulnerability
- Steps to reproduce
- Potential impact
- Suggested fix (if any)

## Response Timeline

- **Acknowledgment**: Within 48 hours
- **Initial assessment**: Within 1 week
- **Fix timeline**: Depends on severity, typically within 30 days for critical issues

## Scope

The following are in scope:
- AgenticKode backend API
- AgenticKode frontend application
- Worker pipeline and phase execution
- SSH/workspace server interactions
- Authentication and authorization
- Data handling and encryption

The following are out of scope:
- Third-party AI agent vulnerabilities (Ollama, OpenHands, Claude CLI)
- Third-party git provider vulnerabilities (GitHub, GitLab, Gitea, Bitbucket)
- Issues in dependencies (report these to the upstream project)

## Supported Versions

| Version | Supported |
|---------|-----------|
| Latest main | Yes |
| Older releases | Best effort |

## Security Best Practices for Self-Hosting

- Keep the login on (`AUTH_DISABLED=false`). Use HTTPS when AgenticKode is reached over a network:
  the password and the tokens are sent with the requests
- An API token can do everything the admin can, except manage tokens. Make one per program and delete it when unused
- Use strong, unique values for all secrets in `.env`
- Set an unprivileged `PLATFORM_USER`. Without it terminals and agents in the backend container run as
  root there, and the limited token they get does not hold them back. A conversation that began before
  you set it goes on as root: close it and start a new one
- Set a worker user on every workspace server that AgenticKode reaches as root. Agents, git, hooks and
  scripts then work in project folders as that user, never as root
- Set one on the local server (`platform`) as well. Without it the agents of runs are root in the backend
  container. [Steps](README.md#runs-on-the-local-server-root-or-a-worker-user)
- Do not add the worker user to the `docker` group: that is the same as making it root
- Keep Docker images and dependencies up to date
- Enable encrypted backups when exporting configuration
- Restrict SSH key access to only the workspace servers that need it

### What a worker user does not protect

- **A server that AgenticKode reaches as root and that has no worker user.** Some agents run there as the
  user `coder`, but git works in the same folders as root. An agent can leave a git hook that root runs.
- **The local server without a worker user, which is the default.** Agents of runs are root in the backend
  container. They can read the settings, keys and database of AgenticKode, and through the Docker socket of the
  compose file they can control the machine
- **The keys and logins of root.** Setting up the worker user, every sync and most runs copy root's git key and agent
  login into its home folder, so an agent can read and use them. Do not give root a key that can do more
- **The host behind `PLATFORM_SSH_HOST`.** AgenticKode logs in there as root. Agents with the limited token
  can run commands on every server except the local one, as its login user. So with this setting they are
  root on that host
- **Projects on the same server from each other.** They share one worker user
