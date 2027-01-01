"""Scoped read models for personal history and workspace operations."""
import math
from sqlalchemy import func, select
from .models import Conversation, Dataset, Run, TraceSpan, ModelCall
from .runs import ACTIVE, TERMINAL
from .security import error

STAGES = ("context", "interpret", "resume", "validate", "compile", "guard", "execute", "visualize", "persist")


def filter_status(stmt, column, status):
    if not status:
        return stmt
    if status == "ACTIVE":
        return stmt.where(column.in_(ACTIVE))
    if status not in ACTIVE | TERMINAL:
        error(422, "INVALID_STATUS", "任务状态无效")
    return stmt.where(column == status)


def history(s, wid, user_id, limit, offset, q, dataset_id, status):
    # Rank only this owner's runs. Matching older questions must not change
    # which run supplies the latest activity time, preview and status.
    owner = (Run.workspace_id == wid, Run.user_id == user_id)
    ranked = select(
        Run.conversation_id, Run.status, Run.created_at, Run.question,
        func.row_number().over(partition_by=Run.conversation_id,
                               order_by=(Run.created_at.desc(), Run.id.desc())).label("rank"),
        func.count().over(partition_by=Run.conversation_id).label("turns")
    ).where(*owner).subquery()
    latest = ranked.c
    activity = func.coalesce(latest.created_at, Conversation.created_at)
    stmt = (select(Conversation, activity, latest.status, latest.question, latest.turns)
            .join(Dataset, Conversation.dataset_id == Dataset.id)
            .outerjoin(ranked, (latest.conversation_id == Conversation.id) & (latest.rank == 1))
            .where(Conversation.workspace_id == wid, Conversation.user_id == user_id,
                   Conversation.deleted.is_(False), Dataset.enabled.is_(True), Dataset.workspace_id == wid))
    if dataset_id:
        stmt = stmt.where(Conversation.dataset_id == dataset_id)
    if q:
        matching = select(Run.conversation_id).where(*owner, Run.question.icontains(q, autoescape=True))
        stmt = stmt.where(Conversation.title.icontains(q, autoescape=True) | Conversation.id.in_(matching))
    stmt = filter_status(stmt, latest.status, status)
    rows = s.execute(stmt.order_by(activity.desc(), Conversation.id).offset(offset).limit(limit))
    return [{"id": c.id, "title": c.title, "dataset_id": c.dataset_id, "created_at": c.created_at,
             "updated_at": updated, "last_status": state, "last_question": preview[:160] if preview else None,
             "turns": turns or 0} for c, updated, state, preview, turns in rows]


def ms(end, start):
    return max(0, int((end - start).total_seconds() * 1000)) if end and start else None


def percentile(data, p):
    return data[math.ceil(len(data) * p) - 1] if data else None


def admin_overview(s, wid):
    scope = Run.workspace_id == wid
    counts = dict(s.execute(select(Run.status, func.count()).where(scope).group_by(Run.status)).all())
    errors = dict(s.execute(select(Run.error_code, func.count()).where(
        scope, Run.error_code.is_not(None)).group_by(Run.error_code).order_by(func.count().desc())).all())
    sample = s.execute(select(Run.created_at, Run.started_at, Run.finished_at).where(
        scope, Run.started_at.is_not(None), Run.finished_at.is_not(None))
        .order_by(Run.finished_at.desc(), Run.id).limit(500)).all()
    durations = sorted(ms(r.finished_at, r.started_at) for r in sample)
    waits = sorted(ms(r.started_at, r.created_at) for r in sample)
    completed = sum(n for status, n in counts.items() if status in TERMINAL)
    calls, cost, tokens, known = s.execute(select(
        func.count(ModelCall.id), func.sum(ModelCall.cost_micro_usd),
        func.sum(ModelCall.input_tokens + ModelCall.output_tokens),
        func.count(ModelCall.input_tokens + ModelCall.output_tokens)
    ).join(Run, ModelCall.run_id == Run.id).where(scope)).one()
    stats = {"sample_size": len(sample), "p50_ms": percentile(durations, .5),
             "p95_ms": percentile(durations, .95), "queue_p95_ms": percentile(waits, .95),
             "success_rate": counts.get("SUCCEEDED", 0) / completed if completed else None,
             "model_calls": calls, "estimated_cost": (cost or 0) / 1_000_000,
             "tokens": (tokens or 0) if known == calls else None}
    return {"counts": counts, "errors": errors, "total": sum(counts.values()), "stats": stats}


def admin_listing(s, wid, limit, offset, status, error_code, run_id):
    overview = admin_overview(s, wid)
    # Explicit projection keeps all message text and result content out of admin queries.
    stmt = select(Run.id, Run.trace_id, Run.status, Run.stage, Run.attempt, Run.error_code, Run.created_at,
                  Run.started_at, Run.finished_at).where(Run.workspace_id == wid)
    stmt = filter_status(stmt, Run.status, status)
    if error_code:
        stmt = stmt.where(Run.error_code == error_code)
    if run_id:
        stmt = stmt.where(Run.id.istartswith(run_id, autoescape=True))
    matched = s.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = s.execute(stmt.order_by(Run.created_at.desc(), Run.id).offset(offset).limit(limit)).all()
    items = []
    for r in rows:
        items.append({"run_id": r.id, "trace_id": r.trace_id or r.id, "status": r.status, "stage": r.stage, "attempt": r.attempt,
                      "error_code": r.error_code, "created_at": r.created_at.isoformat(),
                      "duration_ms": ms(r.finished_at, r.started_at), "queue_ms": ms(r.started_at, r.created_at),
                      "provider": None, "tokens": 0, "estimated_cost": 0, "calls": [], "spans": []})
    by_id = {r["run_id"]: r for r in items}
    if items:
        for span in s.scalars(select(TraceSpan).where(TraceSpan.run_id.in_(by_id.keys()))):
            by_id[span.run_id]["spans"].append({"attempt": span.attempt, "node": span.node,
                                               "elapsed_ms": span.elapsed_ms, "status": span.status})
        for call in s.scalars(select(ModelCall).where(ModelCall.run_id.in_(by_id.keys()))
                              .order_by(ModelCall.created_at, ModelCall.id)):
            item = by_id[call.run_id]
            item["provider"] = call.model
            item["estimated_cost"] += call.cost_micro_usd
            if item["tokens"] is None or call.input_tokens is None or call.output_tokens is None:
                item["tokens"] = None
            else:
                item["tokens"] += call.input_tokens + call.output_tokens
            item["calls"].append({"model": call.model, "status": call.status, "input_tokens": call.input_tokens,
                                  "output_tokens": call.output_tokens, "estimated_cost": call.cost_micro_usd / 1_000_000})
        for item in items:
            item["estimated_cost"] /= 1_000_000
            item["spans"].sort(key=lambda span: (span["attempt"], STAGES.index(span["node"])
                                                 if span["node"] in STAGES else len(STAGES)))
    return {**overview, "matched": matched, "items": items}
