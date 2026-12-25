# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Worker user passwords are stored encrypted or not at all."""

from unittest.mock import AsyncMock, patch

import pytest
from cryptography.fernet import Fernet

from backend.config import settings
from backend.models import WorkspaceServer
from backend.services import encryption
from backend.services.workspace.worker_password import encrypt_stored_passwords

PASSWORD = "s3cret-worker"


@pytest.fixture()
def use_key(monkeypatch):
    def set_key(key: str) -> None:
        monkeypatch.setattr(settings, "encryption_key", key)
        monkeypatch.setattr(encryption, "_fernet", None)

    return set_key


@pytest.fixture()
async def server(db_session) -> WorkspaceServer:
    row = WorkspaceServer(
        name="old-server",
        hostname="10.0.0.1",
        worker_user="coder",
        worker_user_password=PASSWORD,
    )
    db_session.add(row)
    await db_session.commit()
    return row


async def _set_password(client, server_id: int):
    service = "backend.api.servers.worker_user.WorkerUserService"
    with patch("backend.api.servers.worker_user.executor_for_server"), patch(service) as made:
        made.return_value.set_password = AsyncMock(return_value=AsyncMock(error=None))
        return await client.post(
            f"/api/workspace-servers/{server_id}/worker-user/set-password",
            json={"password": "new-password"},
        )


async def test_startup_encrypts_what_older_versions_stored(db_session, server, use_key):
    use_key(Fernet.generate_key().decode())
    await encrypt_stored_passwords(db_session)
    assert server.worker_user_password is None
    assert encryption.decrypt_value(server.worker_user_password_enc) == PASSWORD

    before = server.worker_user_password_enc
    await encrypt_stored_passwords(db_session)
    assert server.worker_user_password_enc == before


@pytest.mark.parametrize("key", ["", "not a key"])
async def test_startup_without_a_working_key_keeps_the_value_and_says_so(
    db_session, server, use_key, caplog, key
):
    use_key(key)
    await encrypt_stored_passwords(db_session)
    assert server.worker_user_password == PASSWORD
    assert server.worker_user_password_enc is None
    assert "ENCRYPTION_KEY" in caplog.text
    assert PASSWORD not in caplog.text


async def test_a_new_password_is_stored_encrypted(client, db_session, server, use_key):
    use_key(Fernet.generate_key().decode())
    answer = (await _set_password(client, server.id)).json()
    assert answer == {"success": True, "error": None, "warning": None}
    await db_session.refresh(server)
    assert server.worker_user_password is None
    assert encryption.decrypt_value(server.worker_user_password_enc) == "new-password"


async def test_without_a_key_a_new_password_is_not_stored_and_the_answer_says_so(
    client, db_session, server, use_key
):
    use_key("")
    answer = (await _set_password(client, server.id)).json()
    assert answer["success"] is True
    assert "did not store" in answer["warning"]
    await db_session.refresh(server)
    assert server.worker_user_password is None
    assert server.worker_user_password_enc is None


async def test_no_server_answer_holds_the_password(client, server):
    for path in ("/api/workspace-servers", f"/api/workspace-servers/{server.id}"):
        text = (await client.get(path)).text
        assert "old-server" in text
        assert "worker_user_password" not in text
        assert PASSWORD not in text
