// XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
// Run with `pnpm test` (node --test, which strips the TypeScript types).
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  applyVoiceEvent, confirmationFor, describeProviders, EMPTY_TRANSCRIPT, parseVoiceEvent, toolReadiness, type Transcript,
  type VoiceEvent,
} from "./voice-events.ts";

const enc = (o: unknown) => new TextEncoder().encode(JSON.stringify(o));
const run = (evs: VoiceEvent[], t: Transcript = EMPTY_TRANSCRIPT) => evs.reduce(applyVoiceEvent, t);

test("parses only well-formed xv events", () => {
  assert.deepEqual(parseVoiceEvent(enc({ type: "state", state: "listening" }), "xv"), { type: "state", state: "listening" });
  assert.equal(parseVoiceEvent(enc({ type: "state", state: "listening" }), "other"), null);
  assert.equal(parseVoiceEvent(new TextEncoder().encode("{not json"), "xv"), null);
  assert.equal(parseVoiceEvent(enc({ type: "transcript", speaker: "robot", text: "hi" }), "xv"), null);
  assert.equal(parseVoiceEvent(enc({ type: "transcript", speaker: "agent", text: "" }), "xv"), null);
  assert.equal(parseVoiceEvent(enc({ type: "mystery" }), "xv"), null);
  assert.deepEqual(parseVoiceEvent(enc({ type: "ended", reason: "caller_hung_up" }), "xv"), { type: "ended", reason: "caller_hung_up" });
  const tool = parseVoiceEvent(enc({ type: "tool", name: "create_lead", label: "Saving your details", status: "succeeded",
    detail: { lead_id: "l1" } }), "xv");
  assert.deepEqual(tool, { type: "tool", name: "create_lead", label: "Saving your details", status: "succeeded", detail: { lead_id: "l1" } });
});

test("joins agent clauses into one line until the agent stops speaking", () => {
  const t = run([
    { type: "state", state: "speaking" },
    { type: "transcript", speaker: "agent", text: "Hello," },
    { type: "transcript", speaker: "agent", text: "how can I help?" },
    { type: "state", state: "listening" },
    { type: "transcript", speaker: "caller", text: "Book me in." },
    { type: "transcript", speaker: "agent", text: "Sure." },
  ]);
  assert.deepEqual(t.lines.map((l) => [l.speaker, l.text]), [
    ["agent", "Hello, how can I help?"], ["caller", "Book me in."], ["agent", "Sure."],
  ]);
  assert.equal(t.agentState, "listening");
  assert.deepEqual(t.lines.map((l) => l.open), [false, false, true]);
});

test("a caller line closes the agent's line", () => {
  const t = run([
    { type: "transcript", speaker: "agent", text: "One" },
    { type: "transcript", speaker: "caller", text: "Wait" },
    { type: "transcript", speaker: "agent", text: "Two" },
  ]);
  assert.equal(t.lines.length, 3);
});

test("finished tools add an action line and a confirmation; running tools add nothing", () => {
  const t = run([
    { type: "tool", name: "book_appointment", label: "Booking the appointment", status: "running" },
    { type: "tool", name: "book_appointment", label: "Booking the appointment", status: "succeeded",
      detail: { id: "a1", reference: "AP-7", calendar: "Main clinic", start: "2026-12-04T10:00", say: "Friday 4 December at 10 AM" } },
    { type: "tool", name: "check_availability", label: "Checking availability", status: "succeeded" },
    { type: "tool", name: "create_lead", label: "Saving your details", status: "succeeded",
      detail: { lead_id: "l 1", qualification_score: 25, callback_scheduled: true } },
  ]);
  assert.deepEqual(t.lines.map((l) => l.text), [
    "Booking the appointment: succeeded", "Checking availability: succeeded", "Saving your details: succeeded",
  ]);
  assert.deepEqual(t.confirmations.map((c) => [c.title, c.text, c.href]), [
    ["Appointment booked", "Friday 4 December at 10 AM on Main clinic, reference AP-7.", "/app/appointments"],
    ["Lead created", "Score 25, a call back is scheduled.", "/app/leads/l%201"],
  ]);
  assert.notEqual(t.confirmations[0].key, t.confirmations[1].key);
});

test("approval and failure are shown, not reported as done", () => {
  const pending = confirmationFor({ type: "tool", name: "book_appointment", label: "Booking", status: "pending_approval" });
  assert.equal(pending?.tone, "amber");
  assert.equal(pending?.href, "/app/tools");
  const failed = confirmationFor({ type: "tool", name: "create_lead", label: "Saving your details", status: "failed" });
  assert.deepEqual([failed?.tone, failed?.text], ["red", "Not done (failed)."]);
  assert.equal(confirmationFor({ type: "tool", name: "check_availability", label: "Checking", status: "failed" }), null);
  const ticket = confirmationFor({ type: "tool", name: "create_ticket", label: "Creating a ticket", status: "succeeded",
    detail: { ticket_id: "t1", reference: "TK-3", priority: "high" } });
  assert.deepEqual([ticket?.text, ticket?.href], ["Reference TK-3, high priority.", "/app/tickets/t1"]);
});

test("the ended event records the reason", () => {
  const t = run([{ type: "ended", reason: "max_duration" }]);
  assert.deepEqual([t.ended, t.endReason], [true, "max_duration"]);
});

test("describes the pinned model, else the first route, with the voice", () => {
  const routes = {
    llm: [{ id: "m1", label: "OpenAI · gpt-4o-mini" }, { id: "m2", label: "Anthropic · claude" }],
    stt: [{ id: "s1", label: "Deepgram · nova-3" }],
    tts: [],
  };
  const p = describeProviders({ llm_model_id: "m2", stt_model_id: null, tts_model_id: "gone", voice: "anushka" }, routes);
  assert.deepEqual(p.map((x) => [x.kind, x.label, x.pinned]), [
    ["llm", "Anthropic · claude", true],
    ["stt", "Deepgram · nova-3 (routing default)", false],
    ["tts", "A model that is no longer routed, voice anushka", true],
  ]);
  const none = describeProviders({ llm_model_id: null, stt_model_id: null, tts_model_id: null, voice: null }, routes);
  assert.equal(none[2].label, "No model routed");
});

test("a tools-unavailable notice is shown once, with the reasons", () => {
  const raw = { type: "notice", code: "tools_unavailable", message: "Nothing was saved.", reasons: ["OpenAI · gpt: no function calling", 3] };
  const ev = parseVoiceEvent(enc(raw), "xv");
  assert.deepEqual(ev, { type: "notice", code: "tools_unavailable", message: "Nothing was saved.",
    reasons: ["OpenAI · gpt: no function calling"] });
  const t = run([ev!, ev!]);
  assert.equal(t.confirmations.length, 1);
  assert.deepEqual([t.confirmations[0].title, t.confirmations[0].tone], ["Nothing was booked or saved", "red"]);
  assert.match(t.confirmations[0].text, /no function calling/);
  assert.equal(parseVoiceEvent(enc({ type: "notice", code: "x" }), "xv"), null);
});

test("tool readiness explains why booking or leads won't work", () => {
  const fc = new Map([["gpt", false], ["claude", true]]);
  const agent = { tools: ["book_appointment", "create_lead"], booking_calendar_id: "cal" };
  assert.deepEqual(toolReadiness(agent, ["claude"], fc, []), { canBook: true, canLead: true, warnings: [] });
  const noFc = toolReadiness(agent, ["gpt"], fc, null);
  assert.deepEqual([noFc.canBook, noFc.canLead], [false, false]);
  assert.match(noFc.warnings[0], /function calling/);
  const noCal = toolReadiness({ ...agent, booking_calendar_id: null }, ["claude"], fc, null);
  assert.deepEqual([noCal.canBook, noCal.canLead], [false, true]);
  assert.match(noCal.warnings[0], /booking calendar/);
  const off = toolReadiness(agent, ["claude"], fc, [{ key: "create_lead", enabled: false, require_approval: false },
    { key: "book_appointment", enabled: true, require_approval: true }]);
  assert.deepEqual([off.canBook, off.canLead], [true, false]);
  assert.equal(off.warnings.length, 2);
  assert.match(off.warnings.join(" "), /turned off.*approve/s);
  assert.deepEqual(toolReadiness({ tools: [], booking_calendar_id: null }, [], fc, null).warnings, []);
});
