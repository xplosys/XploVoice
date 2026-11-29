// XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"use client";
import Link from "next/link";
import { useRef, useState } from "react";
import { Badge, Button, Card, FormError } from "@/components/ui";
import { STATE_LABEL, useVoiceRoom } from "./use-voice-room";
import { Confirmations, TranscriptView } from "./transcript-view";

/** Browser test call. Joins the call's LiveKit room with the microphone; the voice worker joins the same room
 * and runs exactly the engine a phone call uses. Transcript lines arrive as data messages from the worker. */
export function TestCall({ agentId, agentName, versions, latest, hasHours }: {
  agentId: string; agentName: string; versions: { id: string; version: number }[]; latest: string; hasHours: boolean;
}) {
  const [versionId, setVersionId] = useState(latest);
  const [afterHours, setAfterHours] = useState(false);
  const audio = useRef<HTMLDivElement>(null);
  const { phase, live, transcript, error, callId, start: startCall, hangUp } = useVoiceRoom(audio);
  const { lines, agentState, endReason } = transcript;
  const start = () => startCall(agentId, { versionId, afterHours });

  return (
    <Card>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-medium">Test call with {agentName}</h2>
          <p className="text-sm text-slate-600">Speak through your microphone. You can interrupt the agent at any time.</p>
        </div>
        <div className="flex items-center gap-2">
          {phase === "waiting" && <Badge tone="amber">Waiting for the agent…</Badge>}
          {phase === "live" && agentState && <Badge tone={agentState === "speaking" ? "brand" : "green"}>{STATE_LABEL[agentState] ?? agentState}</Badge>}
          {phase === "ended" && <Badge>Call ended{endReason ? `: ${endReason.replaceAll("_", " ")}` : ""}</Badge>}
          {live
            ? <Button variant="secondary" className="text-red-700" onClick={hangUp}>End call</Button>
            : <Button onClick={start}>{phase === "ended" ? "Call again" : "Start call"}</Button>}
        </div>
      </div>
      {!live && (
        <div className="mb-4 flex flex-wrap items-center gap-4 text-sm">
          <label className="flex items-center gap-2">Version
            <select value={versionId} onChange={(e) => setVersionId(e.target.value)} className="rounded-md border border-slate-300 px-2 py-1">
              {versions.map((v) => <option key={v.id} value={v.id}>Version {v.version}{v.id === latest ? " (latest)" : ""}</option>)}
            </select></label>
          {hasHours && <label className="flex items-center gap-2"><input type="checkbox" checked={afterHours} onChange={(e) => setAfterHours(e.target.checked)} /> Simulate after hours</label>}
        </div>
      )}
      <FormError message={error} />
      <TranscriptView lines={lines} agentName={agentName} live={live} />
      {transcript.confirmations.length > 0 && <div className="mt-3"><Confirmations items={transcript.confirmations} /></div>}
      {phase === "ended" && callId && (
        <p className="mt-3 text-sm"><Link className="text-brand-700 underline" href={`/app/calls/${callId}`}>See the transcript and timings</Link></p>
      )}
      <div ref={audio} className="hidden" />
    </Card>
  );
}
