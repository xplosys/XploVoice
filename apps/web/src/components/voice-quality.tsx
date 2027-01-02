// XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
import type { CallQuality } from "@/lib/api";
import { Badge, Card } from "@/components/ui";

export const GRADE_TONE = { good: "green", fair: "amber", poor: "red", not_enough_data: "slate" } as const;
export const GRADE_LABEL = { good: "Good", fair: "Fair", poor: "Poor", not_enough_data: "Not enough to score" } as const;
const ms = (v: number | null) => (v === null ? "—" : `${v.toLocaleString()} ms`);

/** A call's voice quality: how fast the agent answered against the target, and why it lost points. */
export function CallQualityCard({ q }: { q: CallQuality }) {
  return (
    <Card className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-medium">Voice quality</h2>
        <div className="flex items-center gap-2">
          {q.score !== null && <span className="text-2xl font-semibold tabular-nums">{q.score}</span>}
          <Badge tone={GRADE_TONE[q.grade]}>{GRADE_LABEL[q.grade]}</Badge>
        </div>
      </div>
      <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-5">
        <div><dt className="text-slate-500">Replies heard</dt><dd className="font-medium tabular-nums">{q.replies}</dd></div>
        <div><dt className="text-slate-500">Typical reply</dt><dd className="font-medium tabular-nums">{ms(q.p50_ms)}</dd></div>
        <div><dt className="text-slate-500">95% within</dt><dd className="font-medium tabular-nums">{ms(q.p95_ms)}</dd></div>
        <div><dt className="text-slate-500">Within {q.target_ms.toLocaleString()} ms</dt><dd className="font-medium tabular-nums">{q.within_target_percent === null ? "—" : `${q.within_target_percent}%`}</dd></div>
        <div><dt className="text-slate-500">Caller cut in</dt><dd className="font-medium tabular-nums">{q.barge_ins}×</dd></div>
      </dl>
      {q.reasons.length > 0 ? (
        <ul className="list-disc pl-5 text-sm text-slate-700">{q.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
      ) : q.score !== null ? <p className="text-sm text-slate-600">Every reply was heard within the target, with no provider gaps or recoveries.</p> : null}
      <p className="text-xs text-slate-500">Scored from response timings only (no audio or words), against the {q.target_ms.toLocaleString()} ms target for the first audible reply. It is an engineering measure, not a listening test.</p>
    </Card>
  );
}
