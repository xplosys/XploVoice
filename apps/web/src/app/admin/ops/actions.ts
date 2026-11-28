// XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"use server";
// Operations console actions. The API checks the platform-admin flag, the MFA session and the written reason.
import { revalidatePath } from "next/cache";
import { api } from "@/lib/api";
import { failure, str, type ActionState } from "@/lib/actions";

export async function readinessAction(_: ActionState, f: FormData): Promise<ActionState> {
  try {
    const r = await api<{ passed: boolean; blocking_failures: number }>("/admin/v1/ops/readiness/run", { method: "POST", body: { reason: str(f, "reason") } });
    revalidatePath("/admin/ops");
    return { ok: r.passed ? "All blocking checks pass." : `${r.blocking_failures} blocking check(s) fail. A deploy would stop here.` };
  } catch (e) {
    return failure(e);
  }
}

export async function chainAction(_: ActionState, f: FormData): Promise<ActionState> {
  try {
    const r = await api<{ ok: boolean; events: number; chains: number; breaks: { id: number; chain: string; problem: string }[] }>(
      "/admin/v1/ops/audit-chain/verify", { method: "POST", body: { reason: str(f, "reason") } });
    revalidatePath("/admin/ops");
    return r.ok
      ? { ok: `Intact: ${r.events.toLocaleString()} events in ${r.chains} chains, every hash and link recomputed.` }
      : { error: `Broken: ${r.breaks.length} problem(s), first at event ${r.breaks[0].id} (${r.breaks[0].problem}).` };
  } catch (e) {
    return failure(e);
  }
}
