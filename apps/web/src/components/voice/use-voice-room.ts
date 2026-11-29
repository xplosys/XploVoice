// XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"use client";
import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { Room, RoomEvent, Track, type RemoteTrack } from "livekit-client";
import { endCallAction, startCallAction } from "@/app/app/agents/actions";
import { applyVoiceEvent, EMPTY_TRANSCRIPT, parseVoiceEvent, type Transcript } from "./voice-events";

export type Phase = "idle" | "connecting" | "waiting" | "live" | "ended";

export const STATE_LABEL: Record<string, string> = {
  listening: "Listening", thinking: "Thinking", speaking: "Speaking", connected: "Agent joined",
};

/** One browser voice call with an agent. Starts a call (POST /v1/voice/sessions), joins its LiveKit room with the
 * microphone and plays the agent's audio into `audioSink`. The voice worker joins the same room and runs exactly
 * the engine a phone call uses, including the agent's tools; transcript lines arrive as data messages. */
export function useVoiceRoom(audioSink: RefObject<HTMLDivElement | null>) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [transcript, setTranscript] = useState<Transcript>(EMPTY_TRANSCRIPT);
  const [error, setError] = useState<string>();
  const [callId, setCallId] = useState<string>();
  const room = useRef<Room | null>(null);

  useEffect(() => () => { room.current?.disconnect(); }, []);

  const start = useCallback(async (agentId: string, opts: { versionId?: string; afterHours?: boolean } = {}) => {
    setError(undefined); setTranscript(EMPTY_TRANSCRIPT); setCallId(undefined); setPhase("connecting");
    const r = await startCallAction(agentId, opts);
    if (!r.session) { setError(r.error); setPhase("idle"); return; }
    const session = r.session;
    setCallId(session.call_id);
    const rm = new Room({ adaptiveStream: true, dynacast: true });
    room.current = rm;
    rm.on(RoomEvent.TrackSubscribed, (track: RemoteTrack) => {
      if (track.kind === Track.Kind.Audio && audioSink.current) audioSink.current.appendChild(track.attach());
    });
    rm.on(RoomEvent.DataReceived, (payload, _p, _k, topic) => {
      const ev = parseVoiceEvent(payload, topic);
      if (!ev) return;
      setTranscript((t) => applyVoiceEvent(t, ev));
      if (ev.type === "state" && ev.state === "connected") setPhase("live");
      if (ev.type === "ended") { setPhase("ended"); rm.disconnect(); }
    });
    rm.on(RoomEvent.Disconnected, () => setPhase((p) => (p === "idle" ? p : "ended")));
    try {
      await rm.connect(session.livekit_url, session.token);
      await rm.startAudio();
      await rm.localParticipant.setMicrophoneEnabled(true);
      setPhase((p) => (p === "connecting" ? "waiting" : p));
    } catch {
      setError("Could not connect the call. Check that your browser can use the microphone and that the voice service is running.");
      await endCallAction(session.call_id);
      rm.disconnect();
      setPhase("idle");
    }
  }, [audioSink]);

  const hangUp = useCallback(async () => {
    if (callId) await endCallAction(callId);
    room.current?.disconnect();
    setPhase("ended");
  }, [callId]);

  const live = phase === "connecting" || phase === "waiting" || phase === "live";
  return { phase, live, transcript, error, callId, start, hangUp };
}
