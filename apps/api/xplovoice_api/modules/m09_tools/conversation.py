# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""One agent reply, server side: retrieval, the actions already taken on the call, the model, and any tool calls
it makes, looped until the model answers in words (addendum B: "authorized tool execution, when needed").

Voice calls (through the worker's internal API) and text test chats use this same function, so what an agent
can read and do is decided in one place, on the server, never by a worker."""

import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..m03_ai import gateway
from ..m03_ai.adapters.base import ChatMessage, LLMRequest, ToolCall
from ..m05_agents.schemas import AgentConfig
from ..m08_calls import callers
from ..m11_workflows.service import Actor
from ..m12_knowledge.service import reference_block, search
from . import gateway as tools

MAX_TOOL_ROUNDS = 3  # then the model must answer in words

# When no routed language model can call tools, the agent answers without them. It is told so, and the person
# testing is told why (live voice and the test call page show this notice), instead of a booking that never happened.
NO_TOOLS_NOTE = (
    "You cannot book, change or cancel appointments, save leads, create tickets or take any other action on this "
    "call, because those tools are unavailable right now. Never say or imply that you did. If the caller asks for "
    "one, say you have noted the request and the team will follow up."
)
NO_TOOLS_MESSAGE = (
    "The agent could not use its tools (booking, leads, tickets), so nothing was saved. None of the routed "
    "language models can call tools: turn on function calling for the model in the admin AI catalog, or route an "
    "LLM that supports it."
)
TOOL_LABELS = {
    "check_availability": "Checking availability",
    "book_appointment": "Booking the appointment",
    "reschedule_appointment": "Rescheduling",
    "cancel_appointment": "Cancelling",
    "create_lead": "Saving your details",
    "create_ticket": "Creating a ticket",
    "lookup_order": "Looking up the order",
    "send_sms_confirmation": "Sending a confirmation",
    callers.TOOL: callers.LABEL,
}

# What a finished tool may show the person testing the agent (live voice in the AI playground, the test call page):
# references and times only. Never the customer's name, phone number or email, which stay in the tool result.
_DETAIL_KEYS = {
    "book_appointment": ("id", "reference", "calendar", "start", "say"),
    "reschedule_appointment": ("id", "reference", "calendar", "start", "say"),
    "cancel_appointment": ("reference",),
    "create_lead": ("lead_id", "qualification_score", "callback_scheduled"),
    "create_ticket": ("ticket_id", "reference", "priority"),
}


def tool_detail(name: str, status: str, result: Any) -> dict[str, Any] | None:
    """A short, safe summary of what a tool created or changed, for the on-screen confirmation. None when there is
    nothing to confirm (the tool failed, is waiting for approval, or only reads)."""
    keys = _DETAIL_KEYS.get(name)
    if not keys or status != "succeeded" or not isinstance(result, dict):
        return None
    if result.get("booked") is False:  # the caller already had a booking: nothing was created
        return None
    out = {k: result[k] for k in keys if result.get(k) is not None}
    return out or None


@dataclass
class Turn:
    tenant_id: UUID
    country: str
    business_name: str
    call_id: UUID
    version_id: UUID
    cfg: AgentConfig
    source: str  # call | chat
    can_save_name: bool = False  # a phone call from a real number: the caller's name can be saved for it
    caller_name: str | None = None
    info: dict[str, Any] = field(default_factory=dict)  # filled in: retrieval, tools, provider


async def respond(
    turn: Turn,
    s: Session,
    messages: list[ChatMessage],
    *,
    language: str | None,
    request_id: str,
    meter: Callable[[int], gateway.Meter],
    outcome: gateway.Outcome,
    max_tokens: int = 300,
) -> AsyncIterator[dict[str, Any]]:
    """Yields {"t": text} and {"tool": {...}} events. Raises gateway.NoProviderAvailableError like chat_stream."""
    msgs = list(messages)
    user_text = next((m.content for m in reversed(msgs) if m.role == "user"), "")
    extra: list[ChatMessage] = []
    if turn.cfg.knowledge_base_ids and user_text:
        hits = await run_in_threadpool(search, s, list(turn.cfg.knowledge_base_ids), user_text, source=turn.source)
        turn.info["retrieval"] = [
            {
                "document_id": str(h.document_id),
                "chunk_id": h.chunk_id,
                "document": h.document,
                "score": round(h.score, 4),
            }
            for h in hits
        ]
        if hits:
            extra.append(ChatMessage("system", reference_block(hits)))
    note = await run_in_threadpool(tools.actions_note, s, turn.call_id)
    if note:
        extra.append(ChatMessage("system", note))
    if turn.can_save_name and user_text:
        # Captured on the server from what the caller said, so it works with models that can't use tools too. A
        # caller who says a different name than the saved one ("my name is Anam") corrects it.
        last_user = max(i for i, m in enumerate(msgs) if m.role == "user")
        asked = next((m.content for m in reversed(msgs[:last_user]) if m.role == "assistant"), "")
        heard = callers.name_said(user_text) or (None if turn.caller_name else callers.name_answer(asked, user_text))
        if heard and not callers.same_person(heard, turn.caller_name):
            saved = await run_in_threadpool(callers.remember, s, turn.tenant_id, turn.call_id, heard)
            if saved.get("ok"):
                turn.caller_name = saved["name"]
                turn.info.setdefault("tools", []).append(
                    {"name": callers.TOOL, "status": "succeeded", "execution_id": "", "via": "speech"}
                )
    if turn.caller_name:  # also when it was saved earlier in this call, after the prompt was written
        extra.append(ChatMessage("system", f"The caller's name is {turn.caller_name}. Don't ask for it again."))
    head = 1 if msgs and msgs[0].role == "system" else 0
    msgs = msgs[:head] + extra + msgs[head:]
    offered = await run_in_threadpool(tools.specs, s, turn.cfg)
    if turn.can_save_name and not turn.caller_name:
        offered.append(callers.SPEC)
    actor = Actor(tenant_id=turn.tenant_id, country=turn.country, source=turn.source, call_id=turn.call_id)
    used: list[dict[str, Any]] = turn.info.setdefault("tools", [])

    for rnd in range(MAX_TOOL_ROUNDS + 1):
        specs = tuple(offered) if rnd < MAX_TOOL_ROUNDS else ()
        calls: list[ToolCall] = []
        said: list[str] = []
        req = LLMRequest(model="", messages=msgs, max_tokens=max_tokens, tools=specs)
        try:
            stream = gateway.chat_stream(
                meter(rnd), req, language=language, outcome=outcome, prefer=turn.cfg.ai.llm_model_id
            )
            async for ev in stream:
                if isinstance(ev, ToolCall):
                    calls.append(ev)
                else:
                    said.append(ev)
                    yield {"t": ev}
        except gateway.NoProviderAvailableError as e:
            if not specs or said or calls:
                raise
            offered = []  # no model that can use tools is reachable: answer without them rather than fail
            turn.info["tools_unavailable"] = True
            # ...but never let the agent say it booked or saved something it could not (seen in live voice tests)
            msgs.insert(head, ChatMessage("system", NO_TOOLS_NOTE))
            reasons = [f"{k.provider} · {k.model}: {k.reason}" for k in e.skipped]
            reasons += [f"{a.provider} · {a.model}: {a.outcome}" for a in e.attempts]
            yield {"notice": {"code": "tools_unavailable", "message": NO_TOOLS_MESSAGE, "reasons": reasons[:5]}}
            continue
        if not calls:
            return
        msgs.append(ChatMessage("assistant", "".join(said), tool_calls=tuple(calls)))
        for i, c in enumerate(calls[:4]):
            label = TOOL_LABELS.get(c.name, "Working on it")
            yield {"tool": {"name": c.name, "label": label, "status": "running"}}
            if c.name == callers.TOOL:  # built in, not a business tool: it only notes the name on this call
                name = c.arguments.get("name")
                caller_words = " ".join(m.content for m in msgs if m.role == "user")
                res: dict[str, Any]
                if not turn.can_save_name or turn.caller_name:
                    res = {"ok": False, "error": "not_available"}
                elif not callers.was_said(name, caller_words):  # a model must not invent a name ("User")
                    res = {"ok": False, "error": "name_not_said", "hint": "Save only a name the caller said."}
                else:
                    res = await run_in_threadpool(callers.remember, s, turn.tenant_id, turn.call_id, name)
                if res.get("ok"):
                    turn.caller_name = res["name"]
                status = "succeeded" if res.get("ok") else "failed"
                used.append({"name": c.name, "status": status, "execution_id": ""})
                yield {"tool": {"name": c.name, "label": label, "status": status}}
                msgs.append(ChatMessage("tool", json.dumps(res), tool_call_id=c.id))
                continue
            out = await tools.execute(
                actor=actor,
                cfg=turn.cfg,
                version_id=turn.version_id,
                key=c.name,
                args=c.arguments,
                idempotency_key=f"{turn.source}:{turn.call_id}:{request_id}:{rnd}:{i}",
                business_name=turn.business_name,
            )
            used.append({"name": c.name, "status": out.status, "execution_id": str(out.execution_id or "")})
            done = {"name": c.name, "label": label, "status": out.status}
            if detail := tool_detail(c.name, out.status, out.result):
                done["detail"] = detail
            yield {"tool": done}
            msgs.append(ChatMessage("tool", json.dumps(out.result, default=str)[:4000], tool_call_id=c.id))
        for c in calls[4:]:  # more than four in one go: refuse the rest so the model asks again
            msgs.append(ChatMessage("tool", json.dumps({"ok": False, "error": "too_many_tools"}), tool_call_id=c.id))
