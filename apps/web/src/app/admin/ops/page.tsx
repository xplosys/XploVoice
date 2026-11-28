// XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
import Link from "next/link";
import { api, ApiError, type BackupRun, type OpsOverview } from "@/lib/api";
import { getMe } from "@/lib/me";
import { Logo } from "@/components/brand";
import { ActionForm } from "@/components/forms/action-form";
import { ThemePicker } from "@/components/theme-picker";
import { Badge, Card, FormError, Input, Notice } from "@/components/ui";
import { When } from "@/components/when";
import { chainAction, readinessAction } from "./actions";

export const metadata = { title: "Operations · Platform admin · XploVoice" };
export const dynamic = "force-dynamic";

const STATUS = { pass: { tone: "green", mark: "✓" }, warn: { tone: "amber", mark: "!" }, fail: { tone: "red", mark: "✗" } } as const;
const Reason = () => <Input name="reason" required minLength={5} maxLength={500} placeholder="Reason (audited)" aria-label="Reason" />;
const size = (b: number | null) => (b === null ? "—" : b > 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`);
const ago = (iso: string | undefined) => (iso ? (Date.now() - new Date(iso).getTime()) / 3600_000 : Infinity);

function Fresh({ run, maxHours, what }: { run: BackupRun | null; maxHours: number; what: string }) {
  const h = ago(run?.finished_at);
  const ok = run?.status === "succeeded" && h <= maxHours;
  return (
    <Card className="p-4">
      <p className="text-xs text-slate-500">{what}</p>
      <p className="mt-1 flex items-center gap-2 text-lg font-semibold">
        <Badge tone={ok ? "green" : "red"}>{run ? run.status : "never"}</Badge>
        {run && <span className="text-sm font-normal text-slate-600"><When iso={run.finished_at} time /></span>}
      </p>
      <p className="text-xs text-slate-500">{run ? (run.kind === "backup" ? `${size(run.size_bytes)} · ${run.rows_count?.toLocaleString()} rows · ${run.alembic_revision}` : `restored in ${run.details.restore_seconds ?? "—"} s · ${run.details.checks?.filter((c) => c.passed).length ?? 0}/${run.details.checks?.length ?? 0} checks`) : "Alert fires when overdue."} · due every {maxHours >= 48 ? `${maxHours / 24} days` : `${maxHours} h`}</p>
    </Card>
  );
}

export default async function AdminOps() {
  await getMe();
  let denied: string | null = null;
  let ov: OpsOverview | null = null;
  let runs: BackupRun[] = [];
  try {
    [ov, runs] = await Promise.all([api<OpsOverview>("/admin/v1/ops/overview"), api<BackupRun[]>("/admin/v1/ops/backups?limit=12")]);
  } catch (e) {
    if (!(e instanceof ApiError) || e.status !== 403) throw e;
    denied = e.message;
  }
  const check = ov?.latest_check;
  return (
    <div className="min-h-screen bg-slate-50">
      <header className="flex items-center justify-between border-b border-slate-200 bg-white px-6 py-3">
        <div className="flex items-center gap-3"><Logo href="/admin" /><Badge tone="red">Platform admin</Badge></div>
        <nav className="flex items-center gap-4 text-sm"><Link href="/admin" className="text-brand-700 underline">Tenants</Link><Link href="/admin/ai" className="text-brand-700 underline">AI catalog</Link><Link href="/admin/billing" className="text-brand-700 underline">Billing</Link><Link href="/admin/healthcare" className="text-brand-700 underline">Healthcare</Link><Link href="/app" className="text-brand-700 underline">Back to workspace</Link><ThemePicker /></nav>
      </header>
      <main className="mx-auto max-w-6xl space-y-6 p-6">
        <div><h1 className="text-2xl font-semibold">Operations</h1>
          <p className="text-sm text-slate-600">Production readiness checks, encrypted backups and restore drills, and the audit chain. Nothing here shows tenant content. Every view and run is in the platform audit log.</p></div>
        {denied || !ov ? <FormError message={`${denied}. Platform administration needs a platform admin account signed in with two-factor authentication.`} /> : (<>
          <div className="grid gap-4 md:grid-cols-4">
            <Card className="p-4"><p className="text-xs text-slate-500">Environment</p><p className="mt-1 text-lg font-semibold">{ov.environment}</p><p className="font-mono text-xs text-slate-500">release {ov.commit_sha}</p></Card>
            <Card className="p-4"><p className="text-xs text-slate-500">Access tokens</p><p className="mt-1 text-lg font-semibold">{ov.signing}</p><p className="font-mono text-xs text-slate-500">{ov.signing_key_ids.length ? `keys ${ov.signing_key_ids.join(", ")}` : "no signing keys"}</p></Card>
            <Fresh run={ov.last_backup} maxHours={ov.backup_max_age_hours} what="Last encrypted backup" />
            <Fresh run={ov.last_drill} maxHours={ov.restore_drill_max_age_days * 24} what="Last restore drill" />
          </div>
          {ov.environment !== "production" && <Notice>This is {ov.environment}: development defaults are expected here, so they show as warnings. In staging and production the same checks are blocking, and the deploy script stops on any failure.</Notice>}

          <Card className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-lg font-medium">Production readiness</h2>
              {check && <span className="flex items-center gap-2 text-sm"><Badge tone={check.passed ? "green" : "red"}>{check.passed ? "ready" : `${check.blocking_failures} blocking`}</Badge><span className="text-slate-500"><When iso={check.created_at!} time /></span></span>}
            </div>
            <p className="text-sm text-slate-600">Each check reads the live configuration, database catalog or Redis. The same checks run from the command line before every deploy (<span className="font-mono">python -m xplovoice_api.ops preflight</span>).</p>
            {check ? (
              <ul className="divide-y divide-slate-100 text-sm">{check.results.map((r) => (
                <li key={r.key} className="flex gap-3 py-1.5">
                  <Badge tone={STATUS[r.status].tone}>{STATUS[r.status].mark} {r.status}</Badge>
                  <div><span className="font-medium">{r.name}</span>{!r.blocking && <span className="text-xs text-slate-500"> · advisory</span>}<p className="text-slate-600">{r.detail}</p></div>
                </li>))}</ul>
            ) : <p className="text-sm text-slate-500">Not run yet.</p>}
            <ActionForm action={readinessAction} submit="Run readiness checks" className="flex max-w-xl items-center gap-2"><Reason /></ActionForm>
          </Card>

          <Card className="overflow-x-auto p-0">
            <h2 className="px-6 pt-5 text-lg font-medium">Backups and restore drills</h2>
            <p className="px-6 text-sm text-slate-600">Backups are encrypted (AES-256-GCM) before they reach the disk. A drill restores one into a scratch database and checks it: checksum, schema revision, every table&apos;s row count, the audit chain and row-level security. Copying backups off the server is awaiting configuration.</p>
            <table className="mt-3 w-full text-left text-sm">
              <thead className="border-y border-slate-200 text-slate-500"><tr><th className="px-6 py-2 font-medium">When</th><th className="px-3 py-2 font-medium">Kind</th><th className="px-3 py-2 font-medium">Result</th><th className="px-3 py-2 font-medium">File</th><th className="px-6 py-2 font-medium">Detail</th></tr></thead>
              <tbody>{runs.map((r) => (
                <tr key={r.id} className="border-b border-slate-100 last:border-0 align-top">
                  <td className="px-6 py-2"><When iso={r.finished_at} time /></td>
                  <td className="px-3 py-2">{r.kind === "backup" ? "Backup" : "Restore drill"}</td>
                  <td className="px-3 py-2"><Badge tone={r.status === "succeeded" ? "green" : "red"}>{r.status}</Badge></td>
                  <td className="px-3 py-2 font-mono text-xs">{r.file_name ?? "—"}<br /><span className="text-slate-500">{r.sha256 ? `sha256 ${r.sha256.slice(0, 12)}…` : ""}</span></td>
                  <td className="px-6 py-2 text-slate-600">{r.kind === "backup"
                    ? (r.error ?? `${size(r.size_bytes)}, ${r.tables_count} tables, ${r.rows_count?.toLocaleString()} rows, ${r.details.seconds ?? "—"} s`)
                    : (r.details.checks ?? []).map((c) => <div key={c.key}><span className={c.passed ? "text-emerald-700" : "text-red-700"}>{c.passed ? "✓" : "✗"}</span> {c.name}: {c.detail}</div>)}</td>
                </tr>))}
                {runs.length === 0 && <tr><td colSpan={5} className="px-6 py-3 text-slate-500">No backups yet. Run <span className="font-mono">python -m xplovoice_api.ops backup</span>.</td></tr>}</tbody>
            </table>
          </Card>

          <Card className="space-y-3">
            <h2 className="text-lg font-medium">Audit chain</h2>
            <p className="text-sm text-slate-600">Recomputes the hash of every audit event in every organisation and the platform chain, and checks each one links to the one before it. Any edit or deletion, even by someone with database access, shows up here.</p>
            <ActionForm action={chainAction} submit="Verify the audit chain" variant="secondary" className="flex max-w-xl items-center gap-2"><Reason /></ActionForm>
          </Card>

          <Card className="space-y-1 text-sm">
            <h2 className="text-lg font-medium">Limits in force</h2>
            <p className="text-slate-600">Requests up to {ov.max_request_mb} MB · {ov.api_rate_limit_per_minute.toLocaleString()} API requests a minute per address · first audible reply target {ov.voice_latency_target_ms.toLocaleString()} ms · phone calls {ov.telephony_enabled ? "on" : "stopped platform-wide"} · Healthcare Mode {ov.healthcare_enabled ? "available" : "off for the platform"}.</p>
          </Card>
        </>)}
      </main>
    </div>
  );
}
