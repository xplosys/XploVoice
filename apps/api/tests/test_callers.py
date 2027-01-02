# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Caller recognition: a returning caller is greeted by name from their phone number; an unknown caller is asked
for their name, which is saved on the call and remembered for the next call. Names never cross organisations.
Synthetic numbers and the simulated carrier only."""

import json

import pytest
from sqlalchemy import text

from xplovoice_api.modules.m08_calls import callers
from xplovoice_api.modules.m08_calls.models import Call

from .conftest import auth
from .test_telephony import call, ring, setup_org, sql, worker

CALLER = "+919800000042"


@pytest.fixture
def redis_client():
    from xplovoice_api.core.ratelimit import client

    return client()


def boot(client, redis_client, call_id):
    r = client.post(
        f"/internal/v1/calls/{call_id}/bootstrap", headers=worker(redis_client, call_id), json={"worker_id": "w1"}
    )
    assert r.status_code == 200, r.text
    return r.json()["config"]


def say(client, redis_client, call_id, words, rid="turn-0001"):
    body = {"request_id": rid, "language": "en-IN", "messages": [{"role": "user", "content": words}]}
    hdr = worker(redis_client, call_id)
    with client.stream("POST", f"/internal/v1/calls/{call_id}/llm", headers=hdr, json=body) as r:
        assert r.status_code == 200
        return [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]


def test_unknown_caller_is_asked_then_recognised_next_time(client, owner_engine, redis_client):
    t, a, tr, n = setup_org(client, owner_engine)
    first = ring(client, t, "+918041234567", caller=CALLER)["call_id"]
    cfg = boot(client, redis_client, first)
    assert "don't know the caller's name" in cfg["instructions"] and "save_caller_name" in cfg["instructions"]
    assert cfg["greeting"] == "Hello, Sunrise Dental."

    evs = say(client, redis_client, first, "Hi, my name is Priya Sharma.")
    tools = [(e["tool"]["name"], e["tool"]["status"]) for e in evs if "tool" in e]
    assert tools == [("save_caller_name", "running"), ("save_caller_name", "succeeded")]
    assert evs[-1]["done"] is True
    assert call(client, t, first)["caller_name"] == "Priya Sharma"
    row = sql(owner_engine, "select phone, name, source from callers", t["tenant_id"]).one()
    assert tuple(row) == (CALLER, "Priya Sharma", "call")
    # Once saved, the agent isn't offered the step again on this call.
    again = say(client, redis_client, first, "my name is Someone Else", rid="turn-0002")
    assert not [e for e in again if "tool" in e]

    second = ring(client, t, "+918041234567", caller=CALLER)["call_id"]
    cfg = boot(client, redis_client, second)
    assert cfg["greeting"] == "Hi Priya, welcome back. Hello, Sunrise Dental."
    assert "known caller named Priya Sharma" in cfg["instructions"]
    assert call(client, t, second)["caller_name"] == "Priya Sharma"
    assert not [e for e in say(client, redis_client, second, "my name is Priya") if "tool" in e]
    listed = {c["id"]: c for c in client.get("/v1/calls", headers=auth(t)).json()}
    assert listed[second]["caller_name"] == "Priya Sharma"


def test_names_come_from_leads_and_stay_in_their_organisation(client, owner_engine, redis_client):
    t, a, tr, n = setup_org(client, owner_engine)
    sql(
        owner_engine,
        "insert into leads (tenant_id, name, phone, source) values (:t, 'Arjun Mehta', :p, 'manual')",
        t["tenant_id"],
        t=t["tenant_id"],
        p=CALLER,
    )
    cid = ring(client, t, "+918041234567", caller=CALLER)["call_id"]
    assert boot(client, redis_client, cid)["greeting"].startswith("Hi Arjun, welcome back.")

    other, a2, tr2, n2 = setup_org(client, owner_engine, dial="+918041234568")
    cid2 = ring(client, other, "+918041234568", caller=CALLER)["call_id"]
    cfg = boot(client, redis_client, cid2)
    assert "Arjun" not in json.dumps(cfg) and cfg["greeting"] == "Hello, Sunrise Dental."
    assert call(client, other, cid2)["caller_name"] is None


def test_greeting_placeholder_and_non_english_agents(client, owner_engine, redis_client):
    t, a, tr, n = setup_org(client, owner_engine, agent_cfg={"greeting": "Hello {caller_name}, thanks for calling."})
    cid = ring(client, t, "+918041234567", caller=CALLER)["call_id"]
    assert boot(client, redis_client, cid)["greeting"] == "Hello, thanks for calling."
    say(client, redis_client, cid, "my name is Kiran")
    cid = ring(client, t, "+918041234567", caller=CALLER)["call_id"]
    assert boot(client, redis_client, cid)["greeting"] == "Hello Kiran, thanks for calling."

    assert callers.greeting("Namaste, Sunrise Dental.", "Kiran", "hi-IN") == "Namaste, Sunrise Dental."
    assert callers.greeting(None, "Kiran", "en-IN") is None


def test_names_are_cleaned_and_withheld_numbers_are_not_looked_up():
    assert callers.clean_name("  priya   sharma. ") == "priya sharma"
    assert callers.clean_name("") is None and callers.clean_name(None) is None and callers.clean_name(42) is None
    assert callers.clean_name("1234") is None and callers.clean_name("<script>") is None
    assert callers.clean_name("Zoë O'Brien-Nair") == "Zoë O'Brien-Nair"
    assert callers.clean_name("राहुल") == "राहुल"
    sip = dict(channel="sip", direction="inbound", to_number="+918041234567")
    assert callers.caller_number(Call(**sip, from_number=None)) is None
    assert callers.caller_number(Call(**sip, from_number="anonymous")) is None
    assert callers.caller_number(Call(**sip, from_number=CALLER)) == CALLER
    assert callers.caller_number(Call(channel="browser", direction="inbound", from_number=CALLER)) is None
    out = Call(channel="sip", direction="outbound", from_number="+918041234567", to_number=CALLER)
    assert callers.caller_number(out) == CALLER


def test_callers_table_forces_rls(owner_engine):
    with owner_engine.connect() as c:
        assert c.execute(text("select relforcerowsecurity from pg_class where relname = 'callers'")).scalar() is True
        assert c.execute(text("select has_table_privilege('xplovoice_app', 'callers', 'DELETE')")).scalar() is True


def test_purging_a_call_clears_the_caller_name(client, owner_engine, redis_client):
    from xplovoice_api.core.db import session_scope

    t, a, tr, n = setup_org(client, owner_engine)
    cid = ring(client, t, "+918041234567", caller=CALLER)["call_id"]
    boot(client, redis_client, cid)
    say(client, redis_client, cid, "my name is Priya")
    assert call(client, t, cid)["caller_name"] == "Priya"
    with session_scope(tenant_id=t["tenant_id"]) as s:
        assert s.execute(text("select purge_call_content(:c)"), {"c": cid}).scalar() is True
    assert call(client, t, cid)["caller_name"] is None
