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


def clean_name(value: Any) -> str | None:
    """A name fit to save and say back: trimmed, one line, letters first, no digits or markup."""
    if not isinstance(value, str):
        return None
    name = " ".join(value.split())[:120].strip(" .,'-")
    return name if name and _NAME_OK.match(name) else None


def lookup(s: Session, phone: str) -> str | None:
    """The name this organisation knows for a number: the caller directory first (what a caller told an agent on an
    earlier call), then the newest lead, then the newest named campaign contact."""
    name = s.scalar(select(Caller.name).where(Caller.phone == phone))
    if name:
        return name
    name = s.scalar(
        select(Lead.name).where(Lead.phone == phone, Lead.name != "").order_by(Lead.created_at.desc()).limit(1)
    )
    if name:
        return name
    return s.scalar(
        select(CampaignContact.name)
        .where(CampaignContact.phone == phone, CampaignContact.name != "")
        .order_by(CampaignContact.updated_at.desc())
        .limit(1)
    )


def recognise(s: Session, call: Call) -> str | None:
    """Fills in the call's caller name from the directory, if the number is known. Returns the name."""
    if call.caller_name:
        return call.caller_name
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


def should_ask(call: Call) -> bool:
    """Offer save_caller_name only on a phone call from a real number whose caller is still unknown."""
    return caller_number(call) is not None and not call.caller_name


def prompt_note(call: Call) -> str | None:
    """The instruction added to the agent's prompt for this call."""
    if caller_number(call) is None:
        return None
    if call.caller_name:
        return (
            f"The caller's phone number belongs to a known caller named {call.caller_name}. Greet them by name and "
            "don't ask for their name again. If they say they are someone else, use the name they give."
        )
    return (
        "You don't know the caller's name yet. Early in the call, politely ask for it (once; if they'd rather not "
        f"say, carry on without it). When they tell you, call {TOOL} with the name they said."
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
