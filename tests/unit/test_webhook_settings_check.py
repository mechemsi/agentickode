# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Tests for the startup warning about webhooks without a secret."""

import logging

import pytest

from backend.config import Settings
from backend.services.webhook_settings_check import (
    REQUIRED_WEBHOOK_SETTINGS,
    WEBHOOK_SETTINGS,
    warn_about_unsigned_webhooks,
)

LOGGER = "agentickode.webhooks"


def _settings(value: str, **overrides: str) -> Settings:
    values = {name: value for name in WEBHOOK_SETTINGS | REQUIRED_WEBHOOK_SETTINGS} | overrides
    return Settings().model_copy(update=values)


def test_one_warning_names_each_endpoint_and_its_setting(caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        warn_about_unsigned_webhooks(_settings(""))
    [record] = caplog.records
    for setting, endpoints in WEBHOOK_SETTINGS.items():
        assert setting.upper() in record.getMessage()
        for endpoint in endpoints:
            assert f"/api/webhooks/{endpoint}" in record.getMessage()


@pytest.mark.parametrize(
    ("auth_disabled", "expected"), [(False, "refuse requests without a login"), (True, "unsigned")]
)
def test_the_warning_says_what_happens(caplog, auth_disabled, expected):
    settings = _settings("").model_copy(update={"auth_disabled": auth_disabled})
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        warn_about_unsigned_webhooks(settings)
    assert expected in caplog.text


def test_only_platforms_without_a_secret_are_named(caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        warn_about_unsigned_webhooks(_settings("set", linear_webhook_secret=""))
    [record] = caplog.records
    assert "/api/webhooks/linear (LINEAR_WEBHOOK_SECRET)" in record.getMessage()
    assert "github" not in record.getMessage()


def test_silent_when_every_secret_is_set(caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        warn_about_unsigned_webhooks(_settings("set"))
    assert caplog.records == []


@pytest.mark.parametrize("setting", WEBHOOK_SETTINGS | REQUIRED_WEBHOOK_SETTINGS)
def test_every_named_setting_exists(setting):
    assert setting in Settings.model_fields


def test_endpoints_that_are_off_are_named_too(caplog):
    with caplog.at_level(logging.INFO, logger=LOGGER):
        warn_about_unsigned_webhooks(_settings("set", plane_webhook_secret=""))
    [record] = caplog.records
    assert record.levelno == logging.INFO
    assert record.getMessage().endswith(": /api/webhooks/plane (PLANE_WEBHOOK_SECRET)")


def test_every_webhook_endpoint_is_listed_exactly_once():
    from backend.main import app

    prefix = "/api/webhooks/"
    receivers = [
        path.removeprefix(prefix)
        for path, operations in app.openapi()["paths"].items()
        if path.startswith(prefix) and "post" in operations
    ]
    listed = [
        endpoint
        for by_setting in (WEBHOOK_SETTINGS, REQUIRED_WEBHOOK_SETTINGS)
        for endpoints in by_setting.values()
        for endpoint in endpoints
    ]
    assert sorted(listed) == sorted(receivers)
