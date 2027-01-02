// XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"use client";
import Link from "next/link";
import { useRef, useState } from "react";
import { Mic, Square } from "lucide-react";
import { Badge, Card, FormError, Label, Select } from "@/components/ui";
import { cn } from "@/lib/utils";
import { STATE_LABEL, useVoiceRoom } from "./use-voice-room";
import { Confirmations, TranscriptView } from "./transcript-view";
import type { ProviderLine } from "./voice-events";

export type LiveVoiceAgent = {
  id: string; name: string; versionId: string; version: number; status: string; providers: ProviderLine[];
  canBook: boolean; canLead: boolean; warnings: string[];
};

/** Live voice in the AI playground: one button to talk to an agent from the browser and hear it answer. It is a
 * browser test call (the same path as an agent's Test call page), so the agent's routed models, voice and tools
 * (booking, leads) all run, and the call is metered and listed under Calls like any other. */
export function LiveVoice({ agents }: { agents: LiveVoiceAgent[] }) {
  const [agentId, setAgentId] = useState(agents[0]?.id ?? "");
  const audio = useRef<HTMLDivElement>(null);
  const { phase, live, transcript, error, callId, start, hangUp } = useVoiceRoom(audio);
  const agent = agents.find((a) => a.id === agentId);

  if (!agent) {
    return (
      <Card>
        <h2 className="mb-1 font-medium">Live voice</h2>
        <p className="text-sm text-slate-600">Talk to an agent through your microphone and hear it reply. <Link className="text-brand-700 underline" href="/app/agents/new">Create an agent</Link> first.</p>
      </Card>
    );
  }

  const { agentState, confirmations, endReason } = transcript;
  return (
    <Card>
      <div className="mb-4">
        <h2 className="font-medium">Live voice</h2>
        <p className="text-sm text-slate-600">Press the button and talk. The agent answers out loud, and can book an appointment or save a lead while you talk. You can interrupt it at any time. Unlike the tests below, this is a real test call: it is metered and saved under Calls with its transcript.</p>
      </div>
      <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_auto] md:items-start">
        <div className="space-y-3">
          <div><Label htmlFor="live-agent">Agent</Label>
            <Select id="live-agent" value={agentId} disabled={live} onChange={(e) => setAgentId(e.target.value)}>
              {agents.map((a) => <option key={a.id} value={a.id}>{a.name} (version {a.version})</option>)}
            </Select></div>
          <dl className="grid gap-1 text-xs text-slate-600 sm:grid-cols-[auto_1fr] sm:gap-x-3">
            {agent.providers.map((p) => (
              <div key={p.kind} className="contents"><dt className="font-medium text-slate-700">{p.title}</dt><dd>{p.label}</dd></div>
            ))}
          </dl>
          <div className="flex flex-wrap gap-2 text-xs">
            <Badge tone={agent.canBook ? "green" : "slate"}>{agent.canBook ? "Can book appointments" : "Booking off"}</Badge>
            <Badge tone={agent.canLead ? "green" : "slate"}>{agent.canLead ? "Can create leads" : "Leads off"}</Badge>
            {(!agent.canBook || !agent.canLead) && agent.warnings.length === 0 && (
              <Link className="text-brand-700 underline" href={`/app/agents/${agent.id}`}>Turn on tools in the agent builder</Link>
            )}
          </div>
          {agent.warnings.length > 0 && (
            <ul className="space-y-1 rounded-md border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900">
              {agent.warnings.map((w) => <li key={w}>{w}</li>)}
            </ul>
          )}
        </div>
        <div className="flex flex-col items-center gap-2">
          <button type="button" onClick={live ? hangUp : () => start(agent.id, { versionId: agent.versionId })}
            disabled={phase === "connecting"} aria-pressed={live}
            aria-label={live ? "Stop talking and end the call" : `Start talking to ${agent.name}`}
            className={cn("flex h-24 w-24 items-center justify-center rounded-full text-white shadow transition disabled:opacity-60",
              live ? "bg-red-600 hover:bg-red-700" : "bg-brand-600 hover:bg-brand-700",
              phase === "live" && agentState === "listening" && "ring-4 ring-red-200 animate-pulse")}>
            {live ? <Square className="h-8 w-8" /> : <Mic className="h-9 w-9" />}
          </button>
          <span className="text-sm font-medium">{live ? "Stop" : phase === "ended" ? "Talk again" : "Talk"}</span>
          <div className="h-6">
            {phase === "connecting" && <Badge tone="amber">Connecting…</Badge>}
            {phase === "waiting" && <Badge tone="amber">Waiting for the agent…</Badge>}
            {phase === "live" && agentState && <Badge tone={agentState === "speaking" ? "brand" : "green"}>{STATE_LABEL[agentState] ?? agentState}</Badge>}
            {phase === "ended" && <Badge>Ended{endReason ? `: ${endReason.replaceAll("_", " ")}` : ""}</Badge>}
          </div>
        </div>
      </div>
      <div className="mt-4 space-y-3">
        <FormError message={error} />
        <TranscriptView lines={transcript.lines} agentName={agent.name} live={live} empty="Press Talk to start." />
        <Confirmations items={confirmations} />
        {phase === "ended" && callId && (
          <p className="text-sm"><Link className="text-brand-700 underline" href={`/app/calls/${callId}`}>See the call record, providers used and timings</Link></p>
        )}
      </div>
      <div ref={audio} className="hidden" />
    </Card>
  );
}
