# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Startup check: which webhook endpoints have no secret configured."""

import logging

from backend.config import Settings

logger = logging.getLogger("agentickode.webhooks")

# Setting -> the /api/webhooks/ endpoints that check requests once it is set. Without it
# the login check refuses them (services/auth/access.py), unless the login is switched off.
WEBHOOK_SETTINGS: dict[str, tuple[str, ...]] = {
    "github_webhook_secret": ("github", "github-pr"),
    "gitea_webhook_secret": ("gitea", "gitea-pr"),
    "linear_webhook_secret": ("linear",),
    "discord_public_key": ("discord",),
    "slack_signing_secret": ("slack",),
    "ci_trigger_secret": ("pr-review",),
}

# Setting -> the /api/webhooks/ endpoints that refuse every request until it is set.
REQUIRED_WEBHOOK_SETTINGS: dict[str, tuple[str, ...]] = {
    "github_webhook_secret": ("github-pr-comment",),
    "gitlab_webhook_secret": ("gitlab",),
    "plane_webhook_secret": ("plane",),
    "notion_webhook_secret": ("notion",),
    "sentry_webhook_secret": ("sentry",),
    "datadog_webhook_secret": ("datadog",),
    "grafana_webhook_secret": ("grafana",),
    "pagerduty_webhook_secret": ("pagerduty",),
}


def _without_value(settings: Settings, endpoints_by_setting: dict[str, tuple[str, ...]]) -> str:
    return ", ".join(
        f"/api/webhooks/{endpoint} ({setting.upper()})"
        for setting, endpoints in endpoints_by_setting.items()
        if not getattr(settings, setting)
        for endpoint in endpoints
    )


def warn_about_unsigned_webhooks(settings: Settings) -> None:
    """Name the endpoints without a secret: a warning for the first group, info for the second."""
    unsigned = _without_value(settings, WEBHOOK_SETTINGS)
    if unsigned:
        effect = "accept unsigned" if settings.auth_disabled else "refuse"
        condition = "" if settings.auth_disabled else " without a login"
        logger.warning(
            "These webhook endpoints %s requests%s until the setting in brackets has a value: %s",
            effect,
            condition,
            unsigned,
        )
    switched_off = _without_value(settings, REQUIRED_WEBHOOK_SETTINGS)
    if switched_off:
        logger.info(
            "These webhook endpoints are off until the setting in brackets has a value: %s",
            switched_off,
        )
