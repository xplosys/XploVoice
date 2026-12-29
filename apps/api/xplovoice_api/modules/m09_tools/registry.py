# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""The business tools an agent can be granted (addendum G). Each tool is a fixed server-side function with a
strict input schema; the model only chooses a tool and fills its fields. Nothing here runs SQL, shell commands
or requests the model wrote, and no tool reaches an arbitrary external address.

Tools act on the native workflows (M11) and support (M14). A tool that needs an outside system (an order system
for lookup_order, an SMS provider for delivery) says so instead of pretending."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..m05_agents.schemas import AgentConfig
from ..m08_calls.models import Call
from ..m11_workflows import service as wf
from ..m11_workflows.models import Appointment, BookingCalendar
from ..m14_support import service as support
from ..m14_support.models import NotificationTemplate


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CheckAvailabilityIn(Strict):
    date: str | None = Field(default=None, description="Day to check, YYYY-MM-DD. Leave out for the next free day.")


class BookIn(Strict):
    start: str = Field(description="Exact slot start from check_availability, YYYY-MM-DDTHH:MM, local time.")
    name: str = Field(min_length=1, max_length=120, description="The caller's name.")
    phone: str | None = Field(default=None, max_length=30, description="The caller's phone number, if given.")
    notes: str = Field(default="", max_length=500, description="What the appointment is for, briefly.")
    additional: bool = Field(
        default=False,
        description="True only after you told the caller they already have an appointment and they said they want "
        "another one for a different reason.",
    )


class RescheduleIn(Strict):
    reference: str | None = Field(
        default=None,
        min_length=3,
        max_length=20,
        description="Booking reference, like A-7K3M9Q. Leave out on a phone call to use the caller's own booking.",
    )
    phone: str | None = Field(default=None, max_length=30, description="Phone number the booking was made with.")
    new_start: str = Field(description="New slot start from check_availability, YYYY-MM-DDTHH:MM.")


class CancelIn(Strict):
    reference: str | None = Field(
        default=None,
        min_length=3,
        max_length=20,
        description="Booking reference, like A-7K3M9Q. Leave out on a phone call to use the caller's own booking.",
    )
    phone: str | None = Field(default=None, max_length=30, description="Phone number the booking was made with.")
    reason: str = Field(default="", max_length=300)


class LeadIn(Strict):
    name: str = Field(min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=30)
    email: str | None = Field(default=None, max_length=200)
    company: str = Field(default="", max_length=120)
    interest: str = Field(default="", max_length=1000, description="What they need, in their words.")
    budget: str = Field(default="", max_length=120)
    timeline: str = Field(default="", max_length=120, description="When they want it.")
    wants_callback: bool = Field(default=False, description="True if they asked to be called back.")
    callback_time: str | None = Field(default=None, description="When to call back, YYYY-MM-DDTHH:MM local time.")


class TicketIn(Strict):
    subject: str = Field(min_length=3, max_length=200, description="One-line summary of the problem.")
    description: str = Field(default="", max_length=2000, description="Details the caller gave.")
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    name: str = Field(default="", max_length=120)
    phone: str | None = Field(default=None, max_length=30)


class OrderIn(Strict):
    order_reference: str = Field(min_length=2, max_length=40)


class SmsIn(Strict):
    reference: str = Field(min_length=3, max_length=20, description="Booking reference to confirm by SMS.")


@dataclass
class ToolContext:
    actor: wf.Actor
    cfg: AgentConfig
    business_name: str
    idempotency_key: str


Handler = Callable[[Session, ToolContext, Any], dict[str, Any]]


@dataclass(frozen=True)
class ToolDef:
    key: str
    label: str
    description: str  # for the model
    schema: type[Strict]
    handler: Handler
    module: str
    sensitive_default: bool = False  # needs a person's approval unless the tenant turns that off


def _calendar(s: Session, cfg: AgentConfig) -> BookingCalendar:
    cal = s.get(BookingCalendar, cfg.booking_calendar_id) if cfg.booking_calendar_id else None
    if not cal or cal.status != "active":
        raise wf.WorkflowError("no_calendar", "Online booking isn't set up for this agent.")
    return cal


def _check(s: Session, c: ToolContext, a: CheckAvailabilityIn) -> dict[str, Any]:
    day = None
    if a.date:
        try:
            day = date.fromisoformat(a.date)
        except ValueError:
            raise wf.WorkflowError("invalid_date", "Dates must look like 2026-11-26.") from None
    return wf.availability(s, _calendar(s, c.cfg), day)


def _caller_number(s: Session, c: ToolContext) -> str | None:
    """The other party's number on a phone call (the caller inbound, the person called outbound)."""
    call = s.get(Call, c.actor.call_id) if c.actor.call_id else None
    if not call or call.channel != "sip":
        return None
    return call.to_number if call.direction == "outbound" else call.from_number


def _existing_booking(s: Session, c: ToolContext, a: BookIn) -> dict[str, Any] | None:
    """An upcoming booking for this caller, so the agent says so instead of booking a duplicate. Matched by the
    phone number the caller gave, or else the number they are calling from."""
    numbers = set()
    for raw in (a.phone, _caller_number(s, c)):
        try:
            if n := wf.phone(raw, c.actor.country):
                numbers.add(n)
        except wf.WorkflowError:
            pass
    if not numbers:
        return None
    appt = s.scalar(
        select(Appointment)
        .where(
            Appointment.customer_phone.in_(numbers),
            Appointment.status == "booked",
            Appointment.starts_at > datetime.now(UTC),
        )
        .order_by(Appointment.starts_at)
        .limit(1)
    )
    if not appt:
        return None
    cal = s.get(BookingCalendar, appt.calendar_id)
    assert cal is not None
    when = wf.say_time(appt.starts_at.astimezone(ZoneInfo(cal.timezone)))
    return {
        "booked": False,
        "already_booked": True,
        "existing_appointment": {"reference": appt.reference, "start": when},
        "say": f"Tell the caller there is already an appointment booked with this number on {when}, and ask "
        "whether they want to book another new appointment with the same number. If they say yes, call "
        "book_appointment again with additional set to true. If they say no, give them the existing appointment's "
        f"details: {when}, reference {appt.reference}.",
    }


def _book(s: Session, c: ToolContext, a: BookIn) -> dict[str, Any]:
    cal = _calendar(s, c.cfg)
    if not a.additional and (existing := _existing_booking(s, c, a)):
        return existing
    # Without a number from the caller, keep the one they're calling from, so their next call finds this booking.
    number = a.phone
    if not number:
        try:
            number = wf.phone(_caller_number(s, c), c.actor.country)
        except wf.WorkflowError:  # withheld or unusual caller ID: book without a number, as before
            number = None
    appt = wf.book(s, c.actor, cal.id, start=a.start, name=a.name, phone_number=number, notes=a.notes)
    return {"booked": True, **wf.appointment_payload(appt, cal)}


def _callers_booking(s: Session, c: ToolContext, reference: str | None, phone: str | None) -> Appointment:
    """The booking a caller means: by its reference (checked against the phone number, as before), or, without one,
    the next upcoming booking made with the number they are calling from. A caller ID identifies the caller."""
    if reference:
        return wf.find_appointment(s, reference, phone or _caller_number(s, c), c.actor.country)
    try:
        number = wf.phone(_caller_number(s, c), c.actor.country)
    except wf.WorkflowError:
        number = None
    if not number:
        raise wf.WorkflowError("reference_needed", "Ask the caller for their booking reference.")
    found = s.scalars(
        select(Appointment)
        .where(
            Appointment.customer_phone == number,
            Appointment.status == "booked",
            Appointment.starts_at > datetime.now(UTC),
        )
        .order_by(Appointment.starts_at)
        .limit(5)
    ).all()
    if not found:
        raise wf.WorkflowError("not_found", "There is no upcoming appointment booked with this phone number.")
    if len(found) > 1:  # don't guess: the caller picks, and the agent calls again with that reference
        cals = {
            x.id: x
            for x in s.scalars(select(BookingCalendar).where(BookingCalendar.id.in_({a.calendar_id for a in found})))
        }
        options = "; ".join(
            f"{wf.say_time(a.starts_at.astimezone(ZoneInfo(cals[a.calendar_id].timezone)))} (reference {a.reference})"
            for a in found
        )
        raise wf.WorkflowError(
            "which_booking",
            f"This number has {len(found)} upcoming appointments: {options}. Ask the caller which one they mean, "
            "then call again with its reference.",
        )
    return found[0]


def _reschedule(s: Session, c: ToolContext, a: RescheduleIn) -> dict[str, Any]:
    appt = _callers_booking(s, c, a.reference, a.phone)
    appt = wf.reschedule(s, c.actor, appt, a.new_start)
    cal = s.get(BookingCalendar, appt.calendar_id)
    assert cal is not None
    return {"rescheduled": True, **wf.appointment_payload(appt, cal)}


def _cancel(s: Session, c: ToolContext, a: CancelIn) -> dict[str, Any]:
    appt = _callers_booking(s, c, a.reference, a.phone)
    appt = wf.cancel(s, c.actor, appt, a.reason)
    cal = s.get(BookingCalendar, appt.calendar_id)
    assert cal is not None
    when = wf.say_time(appt.starts_at.astimezone(ZoneInfo(cal.timezone)))
    return {
        "cancelled": True,
        "reference": appt.reference,
        "start": when,
        "say": f"Confirm to the caller that their appointment on {when} (reference {appt.reference}) is cancelled.",
    }


def _lead(s: Session, c: ToolContext, a: LeadIn) -> dict[str, Any]:
    when = None
    if a.callback_time:
        tz = ZoneInfo(c.cfg.business_hours.timezone)
        try:
            when = datetime.fromisoformat(a.callback_time)
        except ValueError:
            raise wf.WorkflowError("invalid_time", "Times must look like 2026-11-26T10:30.") from None
        when = when if when.tzinfo else when.replace(tzinfo=tz)
    elif a.wants_callback:
        when = datetime.now(UTC) + timedelta(hours=1)
    number = a.phone
    if not number:  # the number they're calling from, so sales can call back
        try:
            number = wf.phone(_caller_number(s, c), c.actor.country)
        except wf.WorkflowError:
            number = None
    lead, fu = wf.create_lead(
        s,
        c.actor,
        name=a.name,
        phone_number=number,
        email=a.email,
        company=a.company,
        interest=a.interest,
        budget=a.budget,
        timeline=a.timeline,
        callback_at=when,
    )
    return {
        "lead_created": True,
        "lead_id": str(lead.id),
        "qualification_score": lead.score,
        "rating": "hot" if lead.score >= 75 else "warm" if lead.score >= 50 else "cold",
        "callback_scheduled": fu is not None,
    }


def _ticket(s: Session, c: ToolContext, a: TicketIn) -> dict[str, Any]:
    t = support.create_ticket(
        s, c.actor, subject=a.subject, description=a.description, priority=a.priority, name=a.name, phone_number=a.phone
    )
    return {"ticket_created": True, "ticket_id": str(t.id), "reference": t.reference, "priority": t.priority}


def _order(s: Session, c: ToolContext, a: OrderIn) -> dict[str, Any]:
    raise wf.WorkflowError(
        "not_connected",
        "Order lookups need an order system connected under Integrations (awaiting configuration). "
        "Offer to take a message instead.",
    )


def _sms(s: Session, c: ToolContext, a: SmsIn) -> dict[str, Any]:
    appt = s.scalar(select(Appointment).where(Appointment.reference == a.reference.strip().upper()))
    if not appt or appt.call_id != c.actor.call_id:
        raise wf.WorkflowError("not_found", "I can only confirm a booking made on this call.")
    if not appt.customer_phone:
        raise wf.WorkflowError("no_recipient", "The booking has no phone number to send to.")
    cal = s.get(BookingCalendar, appt.calendar_id)
    assert cal is not None
    local = appt.starts_at.astimezone(ZoneInfo(cal.timezone))
    n = support.send(
        s,
        c.actor,
        key="appointment_confirmation",
        channel="sms",
        recipient=appt.customer_phone,
        values={
            "customer_name": appt.customer_name,
            "reference": appt.reference,
            "date_time": wf.say_time(local),
            "business_name": c.business_name,
        },
        idempotency_key=f"sms-confirm:{appt.id}",
        related_type="appointment",
        related_id=appt.id,
    )
    sent = n.status in ("queued", "sent")
    return {
        "message_queued": sent,
        "note": None
        if sent
        else "The confirmation is saved but can't be sent yet; tell the caller staff will confirm.",
    }


TOOLS: dict[str, ToolDef] = {
    t.key: t
    for t in (
        ToolDef(
            "check_availability",
            "Check appointment availability",
            "List free appointment times on a day. Always call this before booking or rescheduling.",
            CheckAvailabilityIn,
            _check,
            "M11",
        ),
        ToolDef(
            "book_appointment",
            "Book an appointment",
            "Book a free slot returned by check_availability. Confirm the time and name with the caller first. If the "
            "caller already has an upcoming appointment, it tells you instead of booking.",
            BookIn,
            _book,
            "M11",
        ),
        ToolDef(
            "reschedule_appointment",
            "Reschedule an appointment",
            "Move an existing booking to another free slot. On a phone call it finds the caller's own upcoming "
            "booking by their number; otherwise it needs the booking reference.",
            RescheduleIn,
            _reschedule,
            "M11",
        ),
        ToolDef(
            "cancel_appointment",
            "Cancel an appointment",
            "Cancel an existing booking. On a phone call it finds the caller's own upcoming booking by their number; "
            "otherwise it needs the booking reference. Confirm with the caller first, then tell them it is cancelled.",
            CancelIn,
            _cancel,
            "M11",
            sensitive_default=True,
        ),
        ToolDef(
            "create_lead",
            "Capture a lead",
            "Save a caller who makes an enquiry as a sales lead, with what they asked about, budget and timeline "
            "if they said. On a phone call the number they are calling from is saved for the sales team.",
            LeadIn,
            _lead,
            "M11",
        ),
        ToolDef(
            "create_ticket",
            "Create a support ticket",
            "Open a support ticket for a problem the caller reports that you can't solve on the call.",
            TicketIn,
            _ticket,
            "M14",
        ),
        ToolDef(
            "lookup_order",
            "Look up an order",
            "Look up the status of the caller's order by its reference.",
            OrderIn,
            _order,
            "M13",
        ),
        ToolDef(
            "send_sms_confirmation",
            "Send an SMS confirmation",
            "Send the approved SMS confirmation for a booking made on this call.",
            SmsIn,
            _sms,
            "M14",
        ),
    )
}


def json_schema(t: ToolDef) -> dict[str, Any]:
    """The tool's input schema for the model, without pydantic's titles."""

    def strip(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: strip(v) for k, v in node.items() if k != "title"}
        if isinstance(node, list):
            return [strip(v) for v in node]
        return node

    return strip(t.schema.model_json_schema())


def unavailable(s: Session, key: str, cfg: AgentConfig) -> str | None:
    """Why a granted tool can't run for this agent now, or None. Shown in readiness and enforced at run time."""
    if key in ("check_availability", "book_appointment", "reschedule_appointment", "cancel_appointment"):
        cal = s.get(BookingCalendar, cfg.booking_calendar_id) if cfg.booking_calendar_id else None
        if not cal or cal.status != "active":
            return "Choose an active booking calendar for this agent."
    if key == "lookup_order":
        return "Needs an order system connected under Integrations (awaiting configuration)."
    if key == "send_sms_confirmation":
        ok = s.scalar(
            select(NotificationTemplate.id).where(
                NotificationTemplate.key == "appointment_confirmation",
                NotificationTemplate.channel == "sms",
                NotificationTemplate.status == "approved",
            )
        )
        if not ok:
            return "Needs an approved SMS message called appointment_confirmation under Notifications."
    return None


def known(key: str) -> bool:
    return key in TOOLS
