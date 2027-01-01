# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""WorkerUserService — manages non-root OS users on workspace servers."""

from __future__ import annotations

import logging
import shlex
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from backend.config import settings

if TYPE_CHECKING:
    from backend.services.workspace.command_executor import CommandExecutor

logger = logging.getLogger("agentickode.worker_user")

# Agents that need non-root to run (used by CLIAdapter)
_CLI_AGENTS = ["claude", "codex", "aider", "opencode", "gemini", "kimi", "copilot"]


_SSH_FILES = [
    ".ssh/id_ed25519",
    ".ssh/id_ed25519.pub",
    ".ssh/id_rsa",
    ".ssh/id_rsa.pub",
    ".ssh/known_hosts",
]


def as_user_command(user: str, cmd: str) -> str:
    return f"runuser -l {shlex.quote(user)} -s /bin/bash -c {shlex.quote(cmd)}"


def copy_from_root_command(user: str, files: list[str], *, keep_existing: bool = False) -> str:
    """Copies files of root to the same place in the home folder of ``user``, those that exist.

    Root only reads. The user writes, so a link in that home folder leads nowhere they cannot go.
    """
    names = " ".join(shlex.quote(name) for name in files)
    # ponytail: sends all of ~/.claude to skip most of it, list what is missing if that gets slow
    skip = "--skip-old-files " if keep_existing else ""
    unpack = as_user_command(user, f"umask 077 && tar {skip}-xf - -C ~")
    return f"(cd /root && ls -d {names} 2>/dev/null | tar -chf - -T -) | {unpack}"


def copy_keys_command(user: str) -> str:
    modes = "chmod 700 ~/.ssh && find ~/.ssh -maxdepth 1 -type f -exec chmod go-rwx {} +"
    return (
        f"{copy_from_root_command(user, _SSH_FILES)} && "
        f"{as_user_command(user, f'mkdir -p ~/.ssh && {modes}')}"
    )


def copy_agent_logins_command(user: str) -> str:
    """The login of root wins, the user's own settings and sessions stay."""
    return (
        f"{copy_from_root_command(user, ['.claude.json'])} && "
        f"{copy_from_root_command(user, ['.claude'], keep_existing=True)}"
    )


@dataclass
class WorkerUserInfo:
    exists: bool
    username: str
    agents: list[str]
    error: str | None = None


class WorkerUserService:
    """Manages non-root OS users on a remote workspace server via SSH."""

    def __init__(self, ssh: CommandExecutor):
        self._ssh = ssh

    async def setup(
        self,
        username: str = "coder",
        token_overrides: dict[str, str] | None = None,
    ) -> WorkerUserInfo:
        """Create OS user, copy config/SSH keys, verify agents.

        Args:
            username: OS username to create.
            token_overrides: Optional provider→token dict from DB GitConnections.
                If a provider key exists, it overrides the .env token.

        Agents are installed directly as the worker user (via
        ``AgentInstallService.install_agent(as_user=...)``) rather than
        installed on root and copied.  This method only creates the user
        and copies config/credentials needed before the install step.
        """
        safe_user = shlex.quote(username)
        home = shlex.quote(f"/home/{username}")

        # Create user idempotently
        # Older versions left files of root there. chown -hR changes links, not what they lead to.
        create_cmd = (
            f"{{ id -u {safe_user} >/dev/null 2>&1 || useradd -m -s /bin/bash {safe_user}; }} && "
            f"{{ mkdir -p {home} && chown -hR {safe_user}: {home}; true; }}"
        )
        _, stderr, rc = await self._ssh.run_command(create_cmd, timeout=60)
        if rc != 0:
            return WorkerUserInfo(
                exists=False,
                username=username,
                agents=[],
                error=f"Failed to create user: {stderr.strip()}",
            )

        env_lines = self._build_env_vars(token_overrides=token_overrides)
        cred_lines = self._build_git_credentials(token_overrides=token_overrides)
        for name, lines in ((".agentickode_env", env_lines), (".git-credentials", cred_lines)):
            if not lines:
                continue
            _, stderr, rc = await self._write_private_file(username, name, lines)
            if rc != 0:
                return self._environment_error(username, stderr)

        # In .bashrc, so that terminals have them too
        bashrc = [(".local/bin", 'export PATH="$HOME/.local/bin:$PATH"')]
        if env_lines:
            bashrc.append(("agentickode_env", "[ -f ~/.agentickode_env ] && . ~/.agentickode_env"))
        user_cmds = [
            "mkdir -p ~/.local/bin",
            "{ ! command -v git >/dev/null || { git config --global user.name agentickode && "
            "git config --global user.email agentickode@localhost; }; }",
            *(
                f"{{ grep -q {shlex.quote(mark)} ~/.bashrc 2>/dev/null || "
                f"echo {shlex.quote(line)} >> ~/.bashrc; }}"
                for mark, line in bashrc
            ),
        ]
        if cred_lines:
            user_cmds.append("git config --global credential.helper store")
        setup_script = " && ".join(
            [
                copy_agent_logins_command(username),
                copy_keys_command(username),
                # May have ProxyCommand etc.
                copy_from_root_command(username, [".ssh/config"]),
                as_user_command(username, " && ".join(user_cmds)),
            ]
        )
        _, stderr, rc = await self._ssh.run_command(setup_script, timeout=60)
        if rc != 0:
            return self._environment_error(username, stderr)

        agents = await self._check_worker_agents(username)
        return WorkerUserInfo(exists=True, username=username, agents=agents)

    @staticmethod
    def _environment_error(username: str, stderr: str) -> WorkerUserInfo:
        return WorkerUserInfo(
            exists=True,
            username=username,
            agents=[],
            error=f"Failed to set up user environment: {stderr.strip()}",
        )

    async def _write_private_file(
        self, username: str, name: str, lines: list[str]
    ) -> tuple[str, str, int]:
        """Write tokens over stdin: other users of the server can read command lines.

        An old file is removed first, so the new one never keeps a wider mode.
        """
        cmd = f"rm -f ~/{name} && umask 077 && set -C && cat > ~/{name}"
        return await self._ssh.run_command(
            as_user_command(username, cmd), timeout=15, stdin="\n".join(lines) + "\n"
        )

    async def check_status(self, username: str = "coder") -> WorkerUserInfo:
        """Check if user exists and has binaries."""
        safe_user = shlex.quote(username)
        _, _, rc = await self._ssh.run_command(f"id -u {safe_user}", timeout=10)
        if rc != 0:
            return WorkerUserInfo(exists=False, username=username, agents=[])
        agents = await self._check_worker_agents(username)
        return WorkerUserInfo(exists=True, username=username, agents=agents)

    async def set_password(self, username: str, password: str) -> WorkerUserInfo:
        """Set the OS password for an existing worker user via chpasswd."""
        if "\n" in password or "\r" in password:  # chpasswd reads one account per line
            return WorkerUserInfo(
                exists=True, username=username, agents=[], error="A password must be one line."
            )
        # On stdin: commands are visible in the process list and end up in errors and logs.
        _, stderr, rc = await self._ssh.run_command(
            "chpasswd", timeout=15, stdin=f"{username}:{password}\n"
        )
        if rc != 0:
            return WorkerUserInfo(
                exists=True,
                username=username,
                agents=[],
                error=f"Failed to set password: {stderr.strip()}",
            )
        return WorkerUserInfo(exists=True, username=username, agents=[])

    async def sync_agents(self, username: str = "coder") -> WorkerUserInfo:
        """Re-sync config/credentials and check agent availability."""
        return await self.setup(username)

    @staticmethod
    def _build_env_vars(token_overrides: dict[str, str] | None = None) -> list[str]:
        """Build environment variable exports for the worker user.

        These are written to ~/.agentickode_env and sourced from .bashrc so that
        agent plugins (github MCP, etc.) and CLI tools have access to tokens.
        If token_overrides contains a provider key, it takes precedence over .env.
        """
        overrides = token_overrides or {}
        lines: list[str] = []

        github_token = overrides.get("github") or settings.github_token
        if github_token:
            lines.append(f"export GITHUB_PERSONAL_ACCESS_TOKEN={shlex.quote(github_token)}")
            lines.append(f"export GITHUB_TOKEN={shlex.quote(github_token)}")

        gitea_token = overrides.get("gitea") or settings.gitea_token
        if gitea_token:
            lines.append(f"export GITEA_TOKEN={shlex.quote(gitea_token)}")

        gitlab_token = overrides.get("gitlab") or settings.gitlab_token
        if gitlab_token:
            lines.append(f"export GITLAB_TOKEN={shlex.quote(gitlab_token)}")

        bb_token = overrides.get("bitbucket") or settings.bitbucket_access_token
        if bb_token:
            lines.append(f"export BITBUCKET_ACCESS_TOKEN={shlex.quote(bb_token)}")

        return lines

    @staticmethod
    def _build_git_credentials(token_overrides: dict[str, str] | None = None) -> list[str]:
        """Build git-credentials lines from configured provider tokens.

        If token_overrides contains a provider key, it takes precedence over .env.
        """
        overrides = token_overrides or {}
        lines: list[str] = []

        github_token = overrides.get("github") or settings.github_token
        if github_token:
            lines.append(f"https://x-access-token:{github_token}@github.com")

        gitea_token = overrides.get("gitea") or settings.gitea_token
        if gitea_token and settings.gitea_url:
            parsed = urlparse(settings.gitea_url)
            host = parsed.hostname or "gitea.local"
            port_part = f":{parsed.port}" if parsed.port and parsed.port != 443 else ""
            scheme = parsed.scheme or "https"
            lines.append(f"{scheme}://ai-agent:{gitea_token}@{host}{port_part}")

        gitlab_token = overrides.get("gitlab") or settings.gitlab_token
        if gitlab_token and settings.gitlab_api_url:
            parsed = urlparse(settings.gitlab_api_url)
            host = parsed.hostname or "gitlab.com"
            lines.append(f"https://oauth2:{gitlab_token}@{host}")

        bb_token = overrides.get("bitbucket") or settings.bitbucket_access_token
        if bb_token:
            lines.append(f"https://x-token-auth:{bb_token}@bitbucket.org")

        return lines

    async def _check_worker_agents(self, username: str) -> list[str]:
        """Discover which CLI agents the worker user can run."""
        home = f"/home/{username}"
        user_path = (
            f"{home}/.local/bin:{home}/.claude/bin:{home}/.claude/local/bin"
            ":/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        )
        safe_user = shlex.quote(username)
        found: list[str] = []
        for agent in _CLI_AGENTS:
            inner = f"export PATH={shlex.quote(user_path)} && command -v {agent}"
            cmd = f"runuser -u {safe_user} -- bash -c {shlex.quote(inner)}"
            _, _, rc = await self._ssh.run_command(cmd, timeout=10)
            if rc == 0:
                found.append(agent)
        return found
