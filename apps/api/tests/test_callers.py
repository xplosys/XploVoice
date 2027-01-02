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
    # Captured on the server from the words themselves, before the model replies.
    assert not [e for e in evs if "tool" in e]
    assert evs[-1]["done"] is True
    assert call(client, t, first)["caller_name"] == "Priya Sharma"
    row = sql(owner_engine, "select phone, name, source from callers", t["tenant_id"]).one()
    assert tuple(row) == (CALLER, "Priya Sharma", "call")
    # Once saved, the agent isn't offered the step again on this call.
    again = say(client, redis_client, first, "Can I book a cleaning for tomorrow?", rid="turn-0002")
    assert not [e for e in again if "tool" in e and e["tool"]["name"] == "save_caller_name"]
    assert call(client, t, first)["caller_name"] == "Priya Sharma"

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
    assert callers.clean_name("  priya   sharma. ") == "Priya Sharma"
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


def test_name_is_captured_from_speech_even_without_tool_support(client, owner_engine, redis_client):
    t, a, tr, n = setup_org(client, owner_engine)
    sql(owner_engine, "update ai_models set function_calling = false where model_key = 'mock-chat'")
    try:
        cid = ring(client, t, "+918041234567", caller=CALLER)["call_id"]
        boot(client, redis_client, cid)
        evs = say(client, redis_client, cid, "Hello, my name is anam and I want to book a cleaning")
        assert evs[-1]["done"] is True and not [e for e in evs if "tool" in e]
        assert call(client, t, cid)["caller_name"] == "Anam"
        events = [e for e in call(client, t, cid)["events"] if e["type"] == "tools.used"]
        assert events and events[0]["data"]["tools"][0]["via"] == "speech"
    finally:
        sql(owner_engine, "update ai_models set function_calling = true where model_key = 'mock-chat'")
    cid = ring(client, t, "+918041234567", caller=CALLER)["call_id"]
    assert boot(client, redis_client, cid)["greeting"] == "Hi Anam, welcome back. Hello, Sunrise Dental."


def test_a_bare_name_after_the_agent_asks_is_captured(client, owner_engine, redis_client):
    t, a, tr, n = setup_org(client, owner_engine)
    cid = ring(client, t, "+918041234567", caller=CALLER)["call_id"]
    boot(client, redis_client, cid)
    body = {
        "request_id": "turn-0002",
        "language": "en-IN",
        "messages": [
            {"role": "assistant", "content": "Sure. May I have your name, please?"},
            {"role": "user", "content": "Anam Khan."},
        ],
    }
    with client.stream("POST", f"/internal/v1/calls/{cid}/llm", headers=worker(redis_client, cid), json=body) as r:
        list(r.iter_lines())
    assert call(client, t, cid)["caller_name"] == "Anam Khan"


def test_stand_in_names_are_never_saved_or_said(client, owner_engine, redis_client):
    t, a, tr, n = setup_org(client, owner_engine)
    sql(
        owner_engine,
        "insert into callers (tenant_id, phone, name) values (:t, :p, 'User')",
        t["tenant_id"],
        t=t["tenant_id"],
        p=CALLER,
    )
    cid = ring(client, t, "+918041234567", caller=CALLER)["call_id"]
    cfg = boot(client, redis_client, cid)
    assert cfg["greeting"] == "Hello, Sunrise Dental." and "never call them" in cfg["instructions"]
    assert call(client, t, cid)["caller_name"] is None
    say(client, redis_client, cid, "my name is user")
    assert call(client, t, cid)["caller_name"] is None
    for stand_in in ("user", "User", "the caller", "Customer", "Test Caller", "sir"):
        assert callers.clean_name(stand_in) is None


def test_calls_without_a_number_use_no_name():
    browser = Call(channel="browser", direction="inbound")
    assert callers.prompt_note(browser) == callers.NO_STAND_IN
    assert callers.greeting("Hi {caller_name}, welcome to Sunrise.", None, "en-IN") == "Hi, welcome to Sunrise."
    withheld = Call(channel="sip", direction="inbound", from_number="anonymous", to_number="+918041234567")
    assert callers.recognise(None, withheld) is None  # type: ignore[arg-type]
    assert "never call them" in callers.prompt_note(withheld)


def test_names_in_what_callers_say():
    said = {
        "Hi, my name is Anam.": "Anam",
        "my name is anam and I want to book": "Anam",
        "Hello this is Anam speaking": "Anam",
        "I'm Rahul from Acme": "Rahul",
        "mera naam Anam hai": "Anam",
        "main Anam bol rahi hoon": "Anam",
        "Haan ji, naam Anam Khan hai": "Anam Khan",
        "My name is Anam. I need an appointment": "Anam",
    }
    for words, name in said.items():
        assert callers.name_said(words) == name, words
    for words in ("I am looking for an appointment", "This is urgent", "hello", "my name is user", "I am fine"):
        assert callers.name_said(words) is None, words
    # A model may only save a name the caller said (the live bug: "User" saved after "Hello" and "Okay").
    assert callers.was_said("Anam", "hello, my name is anam") and callers.was_said("Anam Khan", "it's Anam Khan")
    assert not callers.was_said("User", "Hello. Okay.") and not callers.was_said("Priya", "Hello. Okay.")
    assert callers.name_answer("May I have your name?", "It's Anam") == "Anam"
    assert callers.name_answer("How can I help?", "Anam") is None
    assert callers.name_answer("Your name please?", "I want to book an appointment") is None


def test_caller_ids_without_a_country_code_are_stored_in_e164():
    from xplovoice_api.modules.m06_inbound.service import _caller_e164

    dialled = "+918065583130"
    assert _caller_e164("+7970406576", dialled, "IN") == "+917970406576"  # Plivo sends 7970406576
    assert _caller_e164("07970406576", dialled, "IN") == "+917970406576"
    assert _caller_e164("+917970406576", dialled, "IN") == "+917970406576"
    assert _caller_e164("+14155550123", dialled, "IN") == "+14155550123"
    assert _caller_e164("anonymous", dialled, "IN") == "anonymous"
    assert _caller_e164(None, dialled, "IN") is None


def test_a_caller_can_correct_a_saved_name(client, owner_engine, redis_client):
    t, a, tr, n = setup_org(client, owner_engine)
    sql(
        owner_engine,
        "insert into callers (tenant_id, phone, name) values (:t, :p, 'Priya')",
        t["tenant_id"],
        t=t["tenant_id"],
        p=CALLER,
    )
    cid = ring(client, t, "+918041234567", caller=CALLER)["call_id"]
    assert boot(client, redis_client, cid)["greeting"].startswith("Hi Priya,")
    say(client, redis_client, cid, "No, my name is Anam")
    assert call(client, t, cid)["caller_name"] == "Anam"
    assert sql(owner_engine, "select name from callers", t["tenant_id"]).scalar() == "Anam"
