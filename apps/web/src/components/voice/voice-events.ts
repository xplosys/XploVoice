// XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
/** The data messages the voice worker sends a browser in a LiveKit room (topic "xv"), and how a browser turns them
 * into a transcript and on-screen confirmations. Pure and dependency-free, so it is unit tested with `node --test`
 * and shared by the agent test call page and the live voice panel in the AI playground. */

export type Speaker = "caller" | "agent" | "tool";
export type Line = { speaker: Speaker; text: string; open: boolean };

export type ToolDetail = Record<string, string | number | boolean>;
export type VoiceEvent =
  | { type: "state"; state: string }
  | { type: "transcript"; speaker: "caller" | "agent"; text: string }
  | { type: "tool"; name: string; label: string; status: string; detail?: ToolDetail }
  | { type: "notice"; code: string; message: string; reasons: string[] }
  | { type: "ended"; reason?: string };

/** Something the agent created or changed during the conversation, shown under the transcript. */
export type Confirmation = { key: string; title: string; text: string; href?: string; tone: "green" | "amber" | "red" };

export type Transcript = { lines: Line[]; agentState: string; confirmations: Confirmation[]; ended: boolean;
  endReason?: string };

export const EMPTY_TRANSCRIPT: Transcript = { lines: [], agentState: "", confirmations: [], ended: false };

/** Decodes one data message. Returns null for other topics and for anything that is not a known event. */
export function parseVoiceEvent(payload: Uint8Array, topic?: string): VoiceEvent | null {
  if (topic !== "xv") return null;
  let ev: Record<string, unknown>;
  try {
    ev = JSON.parse(new TextDecoder().decode(payload));
  } catch {
    return null;
  }
  if (!ev || typeof ev !== "object") return null;
  const s = (k: string) => (typeof ev[k] === "string" ? (ev[k] as string) : undefined);
  switch (ev.type) {
    case "state": {
      const state = s("state");
      return state ? { type: "state", state } : null;
    }
    case "transcript": {
      const speaker = s("speaker"), text = s("text");
      return (speaker === "caller" || speaker === "agent") && text ? { type: "transcript", speaker, text } : null;
    }
    case "tool": {
      const name = s("name") ?? "", label = s("label"), status = s("status");
      if (!label || !status) return null;
      const d = ev.detail;
      return { type: "tool", name, label, status, ...(d && typeof d === "object" ? { detail: d as ToolDetail } : {}) };
    }
    case "notice": {
      const code = s("code"), message = s("message");
      const reasons = Array.isArray(ev.reasons) ? ev.reasons.filter((r): r is string => typeof r === "string") : [];
      return code && message ? { type: "notice", code, message, reasons } : null;
    }
    case "ended":
      return { type: "ended", reason: s("reason") };
    default:
      return null;
  }
}

const closeAll = (ls: Line[]) => ls.map((l) => (l.open ? { ...l, open: false } : l));

/** Applies one event. Agent speech arrives clause by clause and is joined into one line until the agent stops
 * speaking or someone else talks. Finished tools add an "Action" line, and a confirmation when they created
 * something. */
export function applyVoiceEvent(t: Transcript, ev: VoiceEvent): Transcript {
  switch (ev.type) {
    case "state":
      return { ...t, agentState: ev.state, lines: ev.state === "speaking" ? t.lines : closeAll(t.lines) };
    case "transcript": {
      const last = t.lines[t.lines.length - 1];
      if (ev.speaker === "agent" && last?.speaker === "agent" && last.open) {
        return { ...t, lines: [...t.lines.slice(0, -1), { ...last, text: `${last.text} ${ev.text}` }] };
      }
      return { ...t, lines: [...closeAll(t.lines), { speaker: ev.speaker, text: ev.text, open: ev.speaker === "agent" }] };
    }
    case "tool": {
      if (ev.status === "running") return t;
      const line: Line = { speaker: "tool", text: `${ev.label}: ${ev.status.replaceAll("_", " ")}`, open: false };
      const c = confirmationFor(ev, t.confirmations.length);
      return { ...t, lines: [...closeAll(t.lines), line], confirmations: c ? [...t.confirmations, c] : t.confirmations };
    }
    case "notice": {
      // shown once per kind of problem, however many turns hit it
      const key = `notice:${ev.code}`;
      if (t.confirmations.some((c) => c.key === key)) return t;
      const why = ev.reasons.length ? ` (${ev.reasons.join("; ")})` : "";
      const c: Confirmation = { key, title: NOTICE_TITLE[ev.code] ?? "Note", text: `${ev.message}${why}`, tone: "red",
        ...(ev.code === "tools_unavailable" ? { href: "/admin/ai" } : {}) };
      return { ...t, confirmations: [...t.confirmations, c] };
    }
    case "ended":
      return { ...t, ended: true, endReason: ev.reason };
  }
}

const NOTICE_TITLE: Record<string, string> = { tools_unavailable: "Nothing was booked or saved" };

const str = (v: unknown) => (v === undefined || v === null ? "" : String(v));

/** The on-screen confirmation for a finished tool, or null when there is nothing to confirm. */
export function confirmationFor(ev: Extract<VoiceEvent, { type: "tool" }>, seq = 0): Confirmation | null {
  const d = ev.detail ?? {};
  const key = `${seq}:${ev.name}`;
  if (ev.status === "pending_approval") {
    return { key, title: ev.label, text: "Waiting for a person to approve it in Tools.", href: "/app/tools", tone: "amber" };
  }
  if (ev.status !== "succeeded") {
    return ["book_appointment", "reschedule_appointment", "cancel_appointment", "create_lead", "create_ticket"].includes(ev.name)
      ? { key, title: ev.label, text: `Not done (${ev.status.replaceAll("_", " ")}).`, tone: "red" }
      : null;
  }
  switch (ev.name) {
    case "book_appointment":
    case "reschedule_appointment": {
      const when = str(d.say) || str(d.start);
      const where = d.calendar ? ` on ${str(d.calendar)}` : "";
      return { key, title: ev.name === "book_appointment" ? "Appointment booked" : "Appointment rescheduled",
        text: `${when}${where}${d.reference ? `, reference ${str(d.reference)}` : ""}.`.replace(/^,\s*/, ""),
        href: "/app/appointments", tone: "green" };
    }
    case "cancel_appointment":
      return { key, title: "Appointment cancelled", text: d.reference ? `Reference ${str(d.reference)}.` : "Cancelled.",
        href: "/app/appointments", tone: "green" };
    case "create_lead": {
      const bits = [d.qualification_score !== undefined ? `Score ${str(d.qualification_score)}` : "",
        d.callback_scheduled ? "a call back is scheduled" : ""].filter(Boolean);
      return { key, title: "Lead created", text: bits.length ? `${bits.join(", ")}.` : "Saved to Leads.",
        href: d.lead_id ? `/app/leads/${encodeURIComponent(str(d.lead_id))}` : "/app/leads", tone: "green" };
    }
    case "create_ticket":
      return { key, title: "Ticket created",
        text: `${d.reference ? `Reference ${str(d.reference)}` : "Saved to Tickets"}${d.priority ? `, ${str(d.priority)} priority` : ""}.`,
        href: d.ticket_id ? `/app/tickets/${encodeURIComponent(str(d.ticket_id))}` : "/app/tickets", tone: "green" };
    default:
      return null;
  }
}

export type ModelChoice = { id: string; label: string };
export type ProviderLine = { kind: "llm" | "stt" | "tts"; title: string; label: string; pinned: boolean };

const KIND_TITLE = { llm: "Language model", stt: "Speech-to-text", tts: "Text-to-speech" } as const;

/** Which LLM, STT and TTS an agent will use: the model it pins, or else the first of the organisation's routes
 * (the gateway falls back down the routes if that one fails). */
export function describeProviders(
  ai: { llm_model_id: string | null; stt_model_id: string | null; tts_model_id: string | null; voice: string | null },
  routes: Record<"llm" | "stt" | "tts", ModelChoice[]>,
): ProviderLine[] {
  return (["llm", "stt", "tts"] as const).map((kind) => {
    const pin = ai[`${kind}_model_id`];
    const list = routes[kind] ?? [];
    let label: string, pinned: boolean;
    if (pin) {
      label = list.find((m) => m.id === pin)?.label ?? "A model that is no longer routed";
      pinned = true;
    } else {
      label = list[0] ? `${list[0].label} (routing default)` : "No model routed";
      pinned = false;
    }
    if (kind === "tts" && ai.voice) label += `, voice ${ai.voice}`;
    return { kind, title: KIND_TITLE[kind], label, pinned };
  });
}

export type ToolPolicy = { key: string; enabled: boolean; require_approval: boolean };
export type ToolReadiness = { canBook: boolean; canLead: boolean; warnings: string[] };

/** Before a live test: can this agent actually book and save leads? Each reason it can't would otherwise only show
 * up as an appointment missing from the calendar. `llmModels` are the models the agent may use (its pin, then the
 * routes); `functionCalling` says which of them can call tools; `policies` is null when the member can't see them. */
export function toolReadiness(
  agent: { tools: string[]; booking_calendar_id: string | null },
  llmModels: string[],
  functionCalling: Map<string, boolean>,
  policies: ToolPolicy[] | null,
): ToolReadiness {
  const warnings: string[] = [];
  const policy = new Map((policies ?? []).map((p) => [p.key, p]));
  const on = (key: string) => agent.tools.includes(key) && policy.get(key)?.enabled !== false;
  for (const [key, name] of [["book_appointment", "Book appointment"], ["create_lead", "Capture a lead"]] as const) {
    if (agent.tools.includes(key) && policy.get(key)?.enabled === false) {
      warnings.push(`${name} is turned off for your organisation in Tools.`);
    }
  }
  let canBook = on("book_appointment") && !!agent.booking_calendar_id;
  let canLead = on("create_lead");
  if (agent.tools.includes("book_appointment") && !agent.booking_calendar_id) {
    warnings.push("Booking needs a booking calendar chosen in the agent builder.");
  }
  if ((canBook || canLead) && !llmModels.some((m) => functionCalling.get(m))) {
    warnings.push("None of this agent's language models can call tools, so it can't book or save leads. "
      + "Turn on function calling for the model in the admin AI catalog, or route an LLM that supports it.");
    canBook = false; canLead = false;
  }
  if (canBook && policy.get("book_appointment")?.require_approval) {
    warnings.push("Bookings wait for a person to approve them in Tools before they appear in Appointments.");
  }
  return { canBook, canLead, warnings };
}
