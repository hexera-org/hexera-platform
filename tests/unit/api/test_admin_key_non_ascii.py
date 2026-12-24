# Responsibility: Pen test C-08 - a non-ASCII credential header is a refusal (403, audited), never a 500.
from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

import meshpipeline.settings.policy as polcfg
from meshpipeline.api.security import secrets_equal
from meshpipeline.api.v1 import admin_billing
from meshpipeline.application import audit


@pytest.fixture
def recorded(monkeypatch):
    calls: list = []
    monkeypatch.setattr(audit, "record", lambda *a, **k: calls.append((a, k)))
    monkeypatch.setattr(polcfg, "ADMIN_API_KEY", "admin-secret-value")
    return calls


@pytest.mark.parametrize("presented", ["caf\xe9", "\u2603", "admin-secret-valu\xe9"])
def test_non_ascii_admin_key_is_a_403_and_audited(recorded, presented):
    with pytest.raises(HTTPException) as err:
        asyncio.run(admin_billing.admin_dep(presented))
    assert err.value.status_code == 403
    assert recorded and recorded[0][0][0] == "admin.authenticate"
    assert recorded[0][1]["outcome"] == "refused"


def test_wrong_ascii_admin_key_is_audited(recorded):
    with pytest.raises(HTTPException) as err:
        asyncio.run(admin_billing.admin_dep("nope"))
    assert err.value.status_code == 403
    assert len(recorded) == 1


def test_right_admin_key_passes(recorded):
    assert asyncio.run(admin_billing.admin_dep(" admin-secret-value ")) is None
    assert recorded == []


def test_secrets_equal_never_raises_on_non_ascii():
    assert secrets_equal("abc", "abc")
    assert not secrets_equal("caf\xe9", "cafe")
    assert not secrets_equal("\udcff", "x")
    assert not secrets_equal(None, "x")
