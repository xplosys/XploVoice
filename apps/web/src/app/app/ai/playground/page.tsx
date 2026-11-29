// XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
import { redirect } from "next/navigation";
import { api, type Agent, type AiProvider, type ToolInfo } from "@/lib/api";
import { modelOptions } from "@/lib/agents";
import { can, getMe } from "@/lib/me";
import { Notice } from "@/components/ui";
import { Playground } from "@/components/forms/ai-playground";
import { LiveVoice, type LiveVoiceAgent } from "@/components/voice/live-voice";
import { describeProviders, toolReadiness } from "@/components/voice/voice-events";

export const metadata = { title: "AI playground · XploVoice" };

/** Agents the live voice panel can call, with the models each will use. Empty when the member can't test calls. */
async function liveAgents(): Promise<LiveVoiceAgent[]> {
  const [agents, options, catalog, policies] = await Promise.all([
    api<Agent[]>("/v1/agents").catch(() => [] as Agent[]),
    modelOptions().catch(() => ({ llm: [], stt: [], tts: [] })),
    api<AiProvider[]>("/v1/ai/catalog").catch(() => [] as AiProvider[]),
    api<ToolInfo[]>("/v1/tools").catch(() => null),
  ]);
  const functionCalling = new Map(catalog.flatMap((p) => p.models.map((m) => [m.id, m.function_calling] as const)));
  return agents.filter((a) => a.status !== "archived").map((a) => {
    const pin = a.config.ai.llm_model_id;
    const llmModels = [...(pin ? [pin] : []), ...options.llm.map((m) => m.id)];
    return {
      id: a.id, name: a.name, versionId: a.version_id, version: a.version, status: a.status,
      providers: describeProviders(a.config.ai, options),
      ...toolReadiness(a.config, llmModels, functionCalling, policies),
    };
  });
}

export default async function PlaygroundPage() {
  const me = await getMe();
  if (!can(me, "ai:test")) redirect("/app");
  const voice = can(me, "calls:test") ? await liveAgents() : null;
  return (
    <div className="space-y-6">
      <div><h1 className="text-2xl font-semibold">AI playground</h1>
        <p className="text-sm text-slate-600">Try your routed models before building agents. Every run is metered like a real call, and nothing you type is stored.</p></div>
      <Notice>Use test content only. Do not enter patient or other personal information here.</Notice>
      {voice && <LiveVoice agents={voice} />}
      <Playground />
    </div>
  );
}
