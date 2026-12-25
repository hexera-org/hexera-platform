# Responsibility: Verify a checkout, a credit checkout, a plan change and the billing portal are the organisation
#   owner's, from a console session: an API key and a member who is not the owner are refused before billing is asked.
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from meshpipeline.api.v1 import billing
from meshpipeline.application.account_service import Member
from meshpipeline.contracts.identity import Credential, Principal

ORG = str(uuid.uuid4())
EMAIL = "a@example.com"


@pytest.fixture
def world(monkeypatch):
    state = {"role": "owner", "member": True, "called": []}

    @asynccontextmanager
    async def _db():
        yield None

    async def _view(db, *, owner_id, organization_id):
        if not state["member"]:
            return SimpleNamespace(organization=None, members=[Member(email=owner_id, name=owner_id, role="owner")])
        return SimpleNamespace(organization=SimpleNamespace(id=organization_id),
                               members=[Member(email=EMAIL, name=EMAIL, role=state["role"])])

    def _called(name):
        async def f(db, **kw):
            state["called"].append(name)
            return "https://billing.example/session"
        return f
    monkeypatch.setattr(billing, "get_db", _db)
    monkeypatch.setattr(billing.account_service, "organization_view", _view)
    for name in ("start_checkout", "start_credit_checkout", "change_plan", "portal_url"):
        monkeypatch.setattr(billing.billing_service, name, _called(name))
    return state


def _who(credential=Credential.signed_header):
    return Principal(owner_id=EMAIL, organization_id=ORG, credential=credential)


def _calls(principal):
    return [
        lambda: billing.start_checkout(billing.CheckoutRequest(plan="pro"), organization_id=ORG, owner_id=EMAIL,
                                       principal=principal),
        lambda: billing.start_credit_checkout(billing.CreditCheckoutRequest(quantity=1), organization_id=ORG,
                                              owner_id=EMAIL, principal=principal),
        lambda: billing.switch_plan(billing.CheckoutRequest(plan="pro"), organization_id=ORG, owner_id=EMAIL,
                                    principal=principal),
        lambda: billing.open_portal(organization_id=ORG, owner_id=EMAIL, principal=principal),
    ]


@pytest.mark.asyncio
async def test_the_owner_from_the_console_reaches_billing(world):
    for call in _calls(_who()):
        assert (await call())["url"]
    assert world["called"] == ["start_checkout", "start_credit_checkout", "change_plan", "portal_url"]


@pytest.mark.asyncio
async def test_an_api_key_is_refused(world):
    for call in _calls(_who(Credential.api_key)):
        with pytest.raises(HTTPException) as exc:
            await call()
        assert exc.value.status_code == 403
    assert world["called"] == []


@pytest.mark.asyncio
async def test_a_member_who_is_not_the_owner_may_only_buy_credits(world):
    world["role"] = "member"
    checkout, credits, plan, portal = _calls(_who())
    assert (await credits())["url"]
    for call in (checkout, plan, portal):
        with pytest.raises(HTTPException) as exc:
            await call()
        assert exc.value.status_code == 403
    assert world["called"] == ["start_credit_checkout"]


@pytest.mark.asyncio
async def test_a_caller_outside_the_organisation_is_refused(world):
    world["member"] = False
    for call in _calls(_who()):
        with pytest.raises(HTTPException) as exc:
            await call()
        assert exc.value.status_code == 403
    assert world["called"] == []
