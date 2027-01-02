# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Caller recognition. On a phone call the other party's number (the caller ID on an inbound call, the dialled
number on an outbound one) is looked up in the organisation's caller directory, then its leads and campaign
contacts. A known caller is greeted by name; an unknown caller is asked for their name early in the call, and
the name they give is saved (save_caller_name) so the next call from that number is recognised.

Everything runs under the call's tenant RLS context: a number is only ever matched inside one organisation.
A caller ID can be spoofed, so a recognised name is used for a friendlier greeting only, never as proof of who
is calling."""

import re
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..m03_ai.adapters.base import ToolSpec
from ..m07_campaigns.models import CampaignContact
from ..m11_workflows.models import Lead
from .models import Call, Caller

TOOL = "save_caller_name"
LABEL = "Noting your name"
E164 = re.compile(r"^\+[1-9]\d{6,14}$")
_NAME_OK = re.compile(r"^[^\W\d_][^\d_@<>{}\[\]\\/|#$%^*=+~`]{0,119}$", re.UNICODE)

SPEC = ToolSpec(
    name=TOOL,
    description=(
        "Save the caller's name once they have told you it, so they are recognised next time they call. "
        "Use only the name the caller said, as they said it. Call this once."
    ),
    parameters={
        "type": "object",
        "properties": {
            "name": {"type": "string", "minLength": 1, "maxLength": 120, "description": "The caller's name."}
        },
        "required": ["name"],
        "additionalProperties": False,
    },
)


def caller_number(call: Call) -> str | None:
    """The other party's number on a phone call, when it is a real E.164 number (not withheld or anonymous)."""
    if call.channel != "sip":
        return None
    num = call.to_number if call.direction == "outbound" else call.from_number
    return num if num and E164.match(num) else None


# Words a model or a speech-to-text engine may put where a name should be. Never saved, never said.
NOT_NAMES = frozenset(
    {
        "user", "the user", "caller", "the caller", "customer", "client", "guest", "unknown", "anonymous",
        "name", "my name", "your name", "none", "null", "n/a", "na", "test caller", "sir", "madam", "maam",
        "ma'am", "friend", "there", "speaking", "calling", "here", "not sure", "no", "yes", "ok", "okay",
        "hello", "hi", "ji", "haan", "nahi",
    }
)  # fmt: skip

# How callers say their name, in English and romanised Hindi/Hinglish as speech-to-text writes it. The name is
# one to three words; anything after it ("and I want to book...") is dropped.
_W = r"[^\W\d_][^\W\d_'.-]*"
_NAME = rf"(?P<name>{_W}(?:\s+{_W}){{0,2}}?)"
_END = r"(?=\s*(?:$|[,.!?;]|\s(?:and|aur|from|se|calling|here|speaking|bol|hai|hain|hoon|hun|hu|i|i'm|im)\b))"
_SAID = [
    re.compile(rf"\bmy\s+name(?:'s|\s+is)\s+{_NAME}{_END}", re.I),
    re.compile(rf"\bname\s+is\s+{_NAME}{_END}", re.I),
    re.compile(rf"\b(?:this\s+is|it'?s|i\s+am|i'?m)\s+{_NAME}\s+(?:here|speaking|calling|from)\b", re.I),
    re.compile(rf"\b(?:this\s+is|i\s+am|i'?m)\s+{_NAME}\s*(?:$|[,.!?])", re.I),
    re.compile(rf"\b(?:mera|meraa)\s+naam\s+{_NAME}\s+(?:hai|he|h)\b", re.I),
    re.compile(rf"\bnaam\s+{_NAME}\s+(?:hai|he|h)\b", re.I),
    re.compile(rf"\b(?:main|mai|mein|me)\s+{_NAME}\s+(?:bol\s+(?:raha|rahi|rha|rhi)|hoon|hun|hu)\b", re.I),
]
# "I am" / "this is" also start ordinary sentences ("I am looking for...", "this is urgent"): only a short
# phrase counts as a name there.
_NOT_AFTER_I_AM = frozenset(
    {"looking", "calling", "trying", "interested", "not", "here", "fine", "good", "ok", "okay", "sorry", "just",
     "a", "an", "the", "very", "so", "going", "having", "available", "free", "busy", "urgent", "regarding",
     "about", "from", "in", "at", "on", "with", "your", "new", "old", "back", "done", "sure", "ready"}
)  # fmt: skip


def clean_name(value: Any) -> str | None:
    """A name fit to save and say back: trimmed, one line, letters first, no digits or markup, and not a stand-in
    like "user" or "caller"."""
    if not isinstance(value, str):
        return None
    name = " ".join(value.split())[:120].strip(" .,'-")
    if not name or not _NAME_OK.match(name) or name.lower() in NOT_NAMES:
        return None
    if name.islower() or name.isupper():  # speech-to-text often writes "anam" or "ANAM"
        name = " ".join(w[:1].upper() + w[1:].lower() for w in name.split())
    return name


def name_answer(asked: str, text: str) -> str | None:
    """A bare name ("Anam", "Anam Khan.") given right after the agent asked for the caller's name."""
    if not re.search(r"\b(?:name|naam)\b", asked or "", re.I):
        return None
    words = re.sub(r"^(?:(?:it'?s|its|ji|haan|yes|sure|okay|ok|hi|hello)[\s,]+)+", "", (text or "").strip(), flags=re.I)
    words = words.strip(" .,!?")
    if not words or len(words.split()) > 3 or any(w.lower() in _NOT_AFTER_I_AM for w in words.split()):
        return None
    return clean_name(words)


def name_said(text: str) -> str | None:
    """The name in what the caller just said ("my name is Anam", "this is Anam speaking", "mera naam Anam hai"),
    so a name is captured even when the AI model can't use tools or doesn't call save_caller_name."""
    for i, rx in enumerate(_SAID):
        m = rx.search(text or "")
        if not m:
            continue
        name = m.group("name")
        first = name.split()[0].lower()
        if i in (2, 3) and (first in _NOT_AFTER_I_AM or len(name.split()) > 2):
            continue
        if first in _NOT_AFTER_I_AM and i >= 4:
            continue
        if clean := clean_name(name):
            return clean
    return None


def lookup(s: Session, phone: str) -> str | None:
    """The name this organisation knows for a number: the caller directory first (what a caller told an agent on an
    earlier call), then the newest lead, then the newest named campaign contact."""
    for q in (
        select(Caller.name).where(Caller.phone == phone),
        select(Lead.name).where(Lead.phone == phone, Lead.name != "").order_by(Lead.created_at.desc()).limit(5),
        select(CampaignContact.name)
        .where(CampaignContact.phone == phone, CampaignContact.name != "")
        .order_by(CampaignContact.updated_at.desc())
        .limit(5),
    ):
        for name in s.scalars(q):
            if clean := clean_name(name):  # skip stand-ins such as "User" or "Test Caller"
                return clean
    return None


def recognise(s: Session, call: Call) -> str | None:
    """Fills in the call's caller name from the directory, if the number is known. Returns the name."""
    if call.caller_name and clean_name(call.caller_name):
        return call.caller_name
    call.caller_name = None
    phone = caller_number(call)
    if phone is None:
        return None
    name = lookup(s, phone)
    if name:
        call.caller_name = name[:120]
    return call.caller_name


def remember(s: Session, tenant_id: UUID, call_id: UUID, value: Any) -> dict[str, Any]:
    """save_caller_name: records the name on the call and in the directory under the caller's number."""
    call = s.scalar(select(Call).where(Call.id == call_id))
    name = clean_name(value)
    if call is None or name is None:
        return {"ok": False, "error": "invalid_name"}
    call.caller_name = name
    phone = caller_number(call)
    if phone is not None:
        s.execute(
            insert(Caller)
            .values(
                tenant_id=tenant_id, phone=phone, name=name, source="call", first_call_id=call.id, last_call_id=call.id
            )
            .on_conflict_do_update(
                index_elements=["tenant_id", "phone"],
                set_={"name": name, "source": "call", "last_call_id": call.id, "updated_at": func.now()},
            )
        )
    s.flush()
    return {"ok": True, "saved": True, "name": name}


def same_person(heard: str, saved: str | None) -> bool:
    """True when the name just heard is the saved one or part of it ("Priya" for a saved "Priya Sharma")."""
    if not saved:
        return False
    return {w.lower() for w in heard.split()} <= {w.lower() for w in saved.split()}


def was_said(name: Any, said: str) -> bool:
    """True when the caller actually said this name on the call (each word of it, in any case)."""
    clean = clean_name(name)
    if not clean:
        return False
    heard = {w.lower() for w in re.findall(r"[^\W\d_][^\W\d_'-]*", said or "")}
    return all(w.lower().strip(".'-") in heard for w in clean.split())


NO_STAND_IN = (
    'Until the caller tells you their name, don\'t address them by any name: never call them "user", '
    '"caller" or "customer", and don\'t guess a name.'
)


def prompt_note(call: Call) -> str | None:
    """The instruction added to the agent's prompt for this call."""
    if caller_number(call) is None:
        return NO_STAND_IN if not call.caller_name else None
    if call.caller_name:
        return (
            f"The caller's phone number belongs to a known caller named {call.caller_name}. Greet them by name and "
            "don't ask for their name again. If they say they are someone else or give another name, use the name "
            "they give."
        )
    return (
        "You don't know the caller's name yet. Early in the call, politely ask for it (once; if they'd rather not "
        f"say, carry on without it). When they tell you, call {TOOL} with the name they said, if you can use "
        f"tools. {NO_STAND_IN}"
    )


def greeting(text: str | None, name: str | None, language: str | None) -> str | None:
    """The opening line. A {caller_name} placeholder is filled in (or dropped when the caller is unknown); without
    one, a known caller on an English-language agent hears "Hi <first name>, welcome back." first. Other languages
    rely on the prompt note, since a fixed English phrase would be wrong there."""
    if not text:
        return text
    if "{caller_name}" in text:
        if name:
            return text.replace("{caller_name}", name)
        out = re.sub(r"[ ,]*\{caller_name\}", "", text)
        return re.sub(r"\s+([,.!?])", r"\1", out).strip()
    if name and (language or "en").lower().startswith("en"):
        return f"Hi {name.split()[0]}, welcome back. {text}"
    return text
