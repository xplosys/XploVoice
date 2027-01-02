# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Voice quality (Phase 9, M08/M16): how fast and how smoothly the agent answered, per call and per agent.

Built only from what each call already stores: the engine's per-turn timings (turn.metrics events), barge-ins,
missing providers, guards that ended the call, and worker recoveries. No audio, transcript or caller number is
read, so this is safe to show to every role that can see calls, including in Healthcare Mode.

The score is an engineering heuristic, not a listening test (it is not MOS): 100, minus points when the 95th
percentile of the first audible reply is over the target (XV_VOICE_LATENCY_TARGET_MS, 1.5 s by default, master
prompt section 7), when no provider could answer, when a worker had to recover the call, when the call failed,
and when the caller cut the agent off on most turns. 85 and above is good, 60 and above fair, below that poor.
"""

import math
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

QUALITY_EVENTS = ("turn.metrics", "barge_in", "no_provider", "guard")
FAILED_ENDINGS = {"no_provider", "unavailable", "error", "worker_lost"}


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile (p in 0..100)."""
    if not values:
        return None
    v = sorted(values)
    k = max(0, min(len(v) - 1, math.ceil(p / 100 * len(v)) - 1))
    return v[k]


class CallQuality(BaseModel):
    replies: int
    greeting_ms: int | None
    p50_ms: int | None
    p95_ms: int | None
    max_ms: int | None
    within_target_percent: float | None
    target_ms: int
    barge_ins: int
    no_provider: int
    recoveries: int
    ended_by: str | None
    score: int | None
    grade: str  # good | fair | poor | not_enough_data
    reasons: list[str]


def score(
    turns: list[dict[str, Any]],
    *,
    barge_ins: int,
    no_provider: int,
    recoveries: int,
    end_reason: str | None,
    target_ms: int,
) -> CallQuality:
    replies = [t for t in turns if t.get("kind") == "reply" and not t.get("interrupted")]
    lat = [float(t["first_audible_ms"]) for t in replies if t.get("first_audible_ms") is not None]
    greeting = next((t.get("first_audible_ms") for t in turns if t.get("kind") == "greeting"), None)
    p50, p95 = percentile(lat, 50), percentile(lat, 95)
    within = round(100 * sum(v <= target_ms for v in lat) / len(lat), 1) if lat else None
    reasons: list[str] = []
    points = 100.0
    if p95 is not None and p95 > target_ms:
        cut = min(40.0, (p95 / target_ms - 1) * 40)
        points -= cut
        reasons.append(f"95% of replies were heard within {int(p95)} ms, over the {target_ms} ms target")
    if no_provider:
        points -= 40
        reasons.append("No AI provider could answer at some point")
    if recoveries:
        points -= min(20, 10 * recoveries)
        reasons.append(f"A voice worker had to recover the call {recoveries} time(s)")
    if end_reason in FAILED_ENDINGS:
        points -= 20
        reasons.append(f"The call ended with {end_reason.replace('_', ' ')}")
    total_replies = sum(1 for t in turns if t.get("kind") == "reply")
    if total_replies >= 2 and barge_ins * 2 > total_replies:
        points -= 10
        reasons.append("The caller interrupted most replies (they may be too long or too slow)")
    enough = bool(lat) or bool(no_provider) or end_reason in FAILED_ENDINGS
    final = max(0, round(points)) if enough else None
    grade = "not_enough_data" if final is None else "good" if final >= 85 else "fair" if final >= 60 else "poor"
    return CallQuality(
        replies=len(replies),
        greeting_ms=int(greeting) if greeting is not None else None,
        p50_ms=int(p50) if p50 is not None else None,
        p95_ms=int(p95) if p95 is not None else None,
        max_ms=int(max(lat)) if lat else None,
        within_target_percent=within,
        target_ms=target_ms,
        barge_ins=barge_ins,
        no_provider=no_provider,
        recoveries=recoveries,
        ended_by=end_reason,
        score=final,
        grade=grade,
        reasons=reasons,
    )


def call_quality(session: Session, *, call_id: UUID, recoveries: int, end_reason: str | None, target_ms: int):
    rows = session.execute(
        text("select type, data from call_events where call_id = :c and type = any(:t) order by id"),
        {"c": call_id, "t": list(QUALITY_EVENTS)},
    ).all()
    turns = [r.data for r in rows if r.type == "turn.metrics"]
    return score(
        turns,
        barge_ins=sum(r.type == "barge_in" for r in rows),
        no_provider=sum(r.type == "no_provider" for r in rows),
        recoveries=recoveries,
        end_reason=end_reason,
        target_ms=target_ms,
    )


class AgentQuality(BaseModel):
    agent_id: str
    agent: str
    calls: int
    replies: int
    p50_ms: int | None
    p95_ms: int | None
    within_target_percent: float | None
    barge_ins_per_call: float | None
    calls_without_provider: int
    recovered_calls: int


class VoiceQualityOut(BaseModel):
    days: int
    target_ms: int
    calls: int
    replies: int
    p50_ms: int | None
    p95_ms: int | None
    within_target_percent: float | None
    stages_p95_ms: dict[str, int | None]
    by_agent: list[AgentQuality]
    by_language: list[dict[str, Any]]


# Plain literal SQL (no interpolation); every value is a bound parameter.
_TOTAL_SQL = (
    "with r as (select c.agent_id, c.id as call_id, coalesce(c.language, '') as language, "
    "(e.data->>'first_audible_ms')::numeric as audible, (e.data->>'stt_ms')::numeric as stt, "
    "(e.data->>'llm_first_token_ms')::numeric as llm, (e.data->>'tts_first_audio_ms')::numeric as tts "
    "from call_events e join calls c on c.id = e.call_id and c.tenant_id = e.tenant_id where e.tenant_id "
    "= app_tenant_id() and e.type = 'turn.metrics' and c.channel <> 'chat' and c.created_at >= :since and"
    " e.data->>'kind' = 'reply' and coalesce(e.data->>'interrupted', 'false') = 'false') select count(*) "
    "as replies, count(distinct call_id) as calls, percentile_disc(0.5) within group (order by audible) "
    "as p50, percentile_disc(0.95) within group (order by audible) as p95, round(100.0 * count(*) filter "
    "(where audible <= :target) / nullif(count(audible), 0), 1) as within, percentile_disc(0.95) within "
    "group (order by stt) as stt95, percentile_disc(0.95) within group (order by llm) as llm95, "
    "percentile_disc(0.95) within group (order by tts) as tts95 from r"
)
_PER_AGENT_SQL = (
    "with r as (select c.agent_id, c.id as call_id, coalesce(c.language, '') as language, "
    "(e.data->>'first_audible_ms')::numeric as audible, (e.data->>'stt_ms')::numeric as stt, "
    "(e.data->>'llm_first_token_ms')::numeric as llm, (e.data->>'tts_first_audio_ms')::numeric as tts "
    "from call_events e join calls c on c.id = e.call_id and c.tenant_id = e.tenant_id where e.tenant_id "
    "= app_tenant_id() and e.type = 'turn.metrics' and c.channel <> 'chat' and c.created_at >= :since and"
    " e.data->>'kind' = 'reply' and coalesce(e.data->>'interrupted', 'false') = 'false') select agent_id,"
    " count(*) as replies, percentile_disc(0.5) within group (order by audible) as p50, "
    "percentile_disc(0.95) within group (order by audible) as p95, round(100.0 * count(*) filter (where "
    "audible <= :target) / nullif(count(audible), 0), 1) as within from r group by agent_id"
)
_BY_LANGUAGE_SQL = (
    "with r as (select c.agent_id, c.id as call_id, coalesce(c.language, '') as language, "
    "(e.data->>'first_audible_ms')::numeric as audible, (e.data->>'stt_ms')::numeric as stt, "
    "(e.data->>'llm_first_token_ms')::numeric as llm, (e.data->>'tts_first_audio_ms')::numeric as tts "
    "from call_events e join calls c on c.id = e.call_id and c.tenant_id = e.tenant_id where e.tenant_id "
    "= app_tenant_id() and e.type = 'turn.metrics' and c.channel <> 'chat' and c.created_at >= :since and"
    " e.data->>'kind' = 'reply' and coalesce(e.data->>'interrupted', 'false') = 'false') select language,"
    " count(*) as replies, percentile_disc(0.95) within group (order by audible) as p95 from r group by "
    "language order by 2 desc"
)


def overview(session: Session, *, since: Any, days: int, target_ms: int) -> VoiceQualityOut:
    p = {"since": since, "target": target_ms}

    tot = session.execute(
        text(_TOTAL_SQL),
        p,
    ).one()
    calls = session.execute(
        text(
            "select c.agent_id, a.name, count(*) as calls, count(*) filter (where c.recoveries > 0) as recovered, "
            "count(*) filter (where exists (select 1 from call_events e where e.call_id = c.id "
            "and e.tenant_id = c.tenant_id and e.type = 'no_provider')) as no_provider, "
            "(select count(*) from call_events e join calls c2 on c2.id = e.call_id and c2.tenant_id = e.tenant_id "
            "where c2.agent_id = c.agent_id and e.type = 'barge_in' and c2.created_at >= :since "
            "and c2.channel <> 'chat') as barge_ins "
            "from calls c join agents a on a.id = c.agent_id and a.tenant_id = c.tenant_id "
            "where c.tenant_id = app_tenant_id() and c.created_at >= :since and c.channel <> 'chat' "
            "and c.ended_at is not null group by c.agent_id, a.name order by count(*) desc"
        ),
        p,
    ).all()
    per_agent = {
        str(r.agent_id): r
        for r in session.execute(
            text(_PER_AGENT_SQL),
            p,
        ).all()
    }
    by_language = [
        {
            "language": r.language or "unknown",
            "replies": r.replies,
            "p95_ms": int(r.p95) if r.p95 is not None else None,
        }
        for r in session.execute(
            text(_BY_LANGUAGE_SQL),
            p,
        ).all()
    ]

    def i(v: Any) -> int | None:
        return int(v) if v is not None else None

    return VoiceQualityOut(
        days=days,
        target_ms=target_ms,
        calls=tot.calls,
        replies=tot.replies,
        p50_ms=i(tot.p50),
        p95_ms=i(tot.p95),
        within_target_percent=float(tot.within) if tot.within is not None else None,
        stages_p95_ms={"stt": i(tot.stt95), "llm_first_token": i(tot.llm95), "tts_first_audio": i(tot.tts95)},
        by_agent=[
            AgentQuality(
                agent_id=str(r.agent_id),
                agent=r.name,
                calls=r.calls,
                replies=per_agent[str(r.agent_id)].replies if str(r.agent_id) in per_agent else 0,
                p50_ms=i(per_agent[str(r.agent_id)].p50) if str(r.agent_id) in per_agent else None,
                p95_ms=i(per_agent[str(r.agent_id)].p95) if str(r.agent_id) in per_agent else None,
                within_target_percent=float(per_agent[str(r.agent_id)].within)
                if str(r.agent_id) in per_agent and per_agent[str(r.agent_id)].within is not None
                else None,
                barge_ins_per_call=round(r.barge_ins / r.calls, 2) if r.calls else None,
                calls_without_provider=r.no_provider,
                recovered_calls=r.recovered,
            )
            for r in calls
        ],
        by_language=by_language,
    )
