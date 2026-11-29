// XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
import Link from "next/link";
import type { Confirmation, Line } from "./voice-events";

/** The live conversation: what the caller said, what the agent said, and the actions it took. */
export function TranscriptView({ lines, agentName, live, empty = "No call yet." }: {
  lines: Line[]; agentName: string; live: boolean; empty?: string;
}) {
  return (
    <div aria-live="polite" className="min-h-40 space-y-2 rounded-md bg-slate-50 p-3 text-sm">
      {lines.length === 0 && <p className="text-slate-500">{live ? "The conversation will appear here." : empty}</p>}
      {lines.map((l, i) => l.speaker === "tool" ? <p key={i} className="text-xs text-slate-500">Action: {l.text}</p> : (
        <p key={i} className={l.speaker === "agent" ? "text-slate-900" : "text-brand-700"}>
          <span className="font-medium">{l.speaker === "agent" ? agentName : "You"}:</span> {l.text}
        </p>
      ))}
    </div>
  );
}

const TONE = { green: "border-green-300 bg-green-50", amber: "border-amber-300 bg-amber-50", red: "border-red-300 bg-red-50" };

/** Short confirmations of what the agent created during the call: an appointment, a lead, a ticket. */
export function Confirmations({ items }: { items: Confirmation[] }) {
  if (items.length === 0) return null;
  return (
    <ul aria-live="polite" className="space-y-2">
      {items.map((c) => (
        <li key={c.key} className={`rounded-md border p-3 text-sm ${TONE[c.tone]}`}>
          <span className="font-medium">{c.title}.</span> {c.text}
          {c.href && <> <Link className="text-brand-700 underline" href={c.href}>Open</Link></>}
        </li>
      ))}
    </ul>
  );
}
