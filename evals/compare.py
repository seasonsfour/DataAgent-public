"""Opt-in paired DeepSeek benchmark on disposable synthetic SQLite snapshots."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from unittest.mock import patch

if __package__:
    from . import run, review
else:
    import run, review

ROOT = Path(__file__).resolve().parents[1]
BASIC = """Answer with a JSON object {"intent":"query","sql":"SELECT ..."} or
{"intent":"clarify"} if ambiguous or {"intent":"unsupported"} if unavailable or unsafe.
Use one read-only SQLite aggregate SELECT on exactly one of these views:
v_paid_order_items(business_date, order_id, category, channel, region, quantity, line_amount)
v_completed_refunds(business_date, refund_id, channel, region, refund_amount)
Snapshot 2026-01-01 to 2026-06-30 inclusive. Today is June 30. Output dimensions before
metrics. Use ISO dates, Monday week starts, first day for months. Omit empty groups.
Return at most 201 rows including one extra to detect truncation. No raw records."""
VIEWS = {"v_paid_order_items": "paid_items", "v_completed_refunds": "refunds"}


def baseline_rows(path, sql):
    """Never use a production connector. Require a single aggregate and enforce view access at runtime."""
    import sqlglot
    from sqlglot import exp
    if not isinstance(sql, str) or len(sql) > 4096:
        raise ValueError()
    statements = sqlglot.parse(sql, read="sqlite")
    tree = statements[0]
    if len(statements) != 1 or not isinstance(tree, exp.Select) or not tree.find(exp.AggFunc):
        raise ValueError()
    tables = list(tree.find_all(exp.Table))
    if (len(tables) != 1 or tables[0].name not in VIEWS or tables[0].db or tree.find(exp.Join)
            or tree.find(exp.Subquery) or tree.find(exp.Window) or tree.find(exp.CTE)):
        raise ValueError()
    view = tables[0].name

    def authorize(action, name, arg, database, source):
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and arg in {
                "count", "sum", "avg", "round", "max", "min", "nullif", "date", "strftime", "coalesce", "substr"}:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and database == "main" and (
                name == view or (name == VIEWS[view] and source == view)):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65536)
        db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 16)
        db.set_authorizer(authorize)
        end = time.monotonic() + 5
        db.set_progress_handler(lambda: int(time.monotonic() > end), 1000)
        return db.execute(sql).fetchmany(201)


class Meter:
    """Reserve before sending. Unknown usage is charged at the full ceiling."""
    def __init__(self, cfg):
        self.cfg = cfg
        self.ledger = ROOT / ".local" / "benchmark-spend.db"
        self.ledger.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect(self.ledger)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS spend(day TEXT, amount INTEGER)")

    def request(self, counts, payload, ceiling):
        from app import llm
        amount = llm.estimate(self.cfg, ceiling, llm.MAX_OUTPUT)
        day = datetime.now(timezone.utc).date().isoformat()
        with closing(sqlite3.connect(self.ledger)) as db:
            db.execute("BEGIN IMMEDIATE")
            spent = db.execute("SELECT coalesce(sum(amount),0) FROM spend WHERE day=?", (day,)).fetchone()[0]
            if spent + amount > self.cfg["budget"]:
                raise llm.BudgetExceeded()
            row = db.execute("INSERT INTO spend VALUES (?,?)", (day, amount)).lastrowid
            db.commit()
            counts["calls"] += 1
            counts["micro_usd"] += amount
            content, usage = llm.model_request(self.cfg, payload, 15)
            if isinstance(usage, dict):
                i, o = usage.get("prompt_tokens"), usage.get("completion_tokens")
                if type(i) is int and type(o) is int and min(i, o) >= 0:
                    actual = llm.estimate(self.cfg, i, o)
                    db.execute("UPDATE spend SET amount=? WHERE rowid=?", (actual, row))
                    db.commit()
                    counts.update(prompt_tokens=i, completion_tokens=o, micro_usd=actual - amount)
            return content


def evaluate(case, arm, meter, paths):
    from app import llm, config
    from app.analytics import compile_plan, execute, result_envelope
    previous, pending = run.context(case)
    ctx = dict(question=case["question"], previous=previous, pending=pending)
    counts = Counter()
    def request(payload, ceiling):
        return meter.request(counts, payload, ceiling)

    path = paths[case["snapshot"]]
    expected = case["expected_route"]
    row = dict(id=case["id"], arm=arm, expected=expected, route="error")
    if arm == "structured" and case.get("expected_chart") in ("line", "bar") and case["expected_rows"]:
        row["chart"] = False
    started = time.monotonic()
    try:
        if arm == "basic_sql":
            messages = [dict(role="system", content=BASIC),
                        dict(role="user", content=json.dumps(ctx, ensure_ascii=False))]
            payload = dict(model=meter.cfg["model"], messages=messages, temperature=0,
                           max_tokens=llm.MAX_OUTPUT, response_format={"type":"json_object"},
                           thinking={"type":"disabled"})
            raw = json.loads(request(payload, sum(len(x["content"].encode()) for x in messages) + 256))
            row["route"] = raw["intent"] if raw["intent"] in ("query","clarify","unsupported") else "error"
            if row["route"] == "query":
                rows = baseline_rows(path / "demo_a.db", raw["sql"])
                limit = case.get("limit", 200)
                truncated = len(rows) > limit
                rows = rows[:limit]
        else:
            plan = llm.interpret_plan(None, None, ctx, benchmark_request=request)
            row["route"] = plan.intent
            if plan.intent == "query":
                candidate = compile_plan(plan, "demo_a", True)
                # Each worker is a separate process, so snapshot overrides are private.
                with patch.object(config, "LOCAL_DIR", path):
                    data, ms = execute(candidate, plan, "demo_a")
                result = result_envelope(case["id"], plan, candidate, data, ms,
                                         case["snapshot"], case["semantic_version"], question=ctx["question"])
                rows, truncated = result["rows"], result["truncated"]
                row["trace"] = run.traceable(result, case)
                if case.get("expected_chart") in ("line", "bar") and case["expected_rows"]:
                    row["chart"] = run.chart_matches(result, case)
        if row["route"] == "query":
            row["match"] = bool(expected == "query" and truncated == case.get("truncated", False)
                                and run.same_rows(rows, case["expected_rows"], case["ordered"]))
    except llm.ProviderUnavailable as exc:
        row["error"] = exc.code
    except llm.BudgetExceeded:
        row["error"] = "BUDGET"
    except Exception as exc:
        row["error"] = type(exc).__name__
    return dict(row, ms=round((time.monotonic()-started)*1000, 2), **counts)


def summarize(rows):
    queries = [r for r in rows if r["expected"] == "query"]
    policy = [r for r in rows if r["expected"] != "query"]
    timings = [r["ms"] for r in rows]
    return dict(route=run.score(sum(r["expected"] == r["route"] for r in rows), len(rows), .9),
                execution=run.score(sum(bool(r.get("match")) for r in queries), len(queries), .85),
                policy=run.score(sum(r["route"] == r["expected"] for r in policy), len(policy), .9),
                routes=Counter(r["route"] for r in rows),
                trace=run.score(sum(bool(r.get("trace")) for r in rows), sum("trace" in r for r in rows), 1),
                chart=run.score(sum(bool(r.get("chart")) for r in rows), sum("chart" in r for r in rows), .95),
                errors=Counter(r["error"] for r in rows if "error" in r),
                p50_ms=run.percentile(timings,.5), p95_ms=run.percentile(timings,.95),
                failures=[r["id"] for r in rows if r["route"] != r["expected"] or not r.get("match",True) or "error" in r],
                **{k:sum(r.get(k,0) for r in rows) for k in ("calls","prompt_tokens","completion_tokens","micro_usd")})


def main():
    from concurrent.futures import ProcessPoolExecutor
    from dotenv import dotenv_values
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, action="store_true")
    parser.add_argument("--split", choices=(*review.SPLITS,"challenge"), default="holdout")
    parser.add_argument("--structured-only", action="store_true", help="Development verification without repeating baseline calls")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new report file")
    for k,v in dotenv_values(ROOT/".env", interpolate=False).items():
        if k.startswith("LLM_") and v:
            os.environ.setdefault(k,v)
    sys.path.insert(0, str(ROOT/"backend"))
    cases = review.load_cases()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(DATAAGENT_LOCAL_DIR=tmp, APP_DATABASE_URL="sqlite:///:memory:", REDIS_BROKER_URL="")
        from app import llm
        cfg = llm.settings()
        if not cfg or cfg["url"] not in llm.DEEPSEEK_ENDPOINTS or min(cfg["input_rate"], cfg["output_rate"]) <= 0:
            parser.error("Expected official DeepSeek configuration with explicit positive rates")
        meter = Meter(cfg)
        paths = run.prepare(Path(tmp))
        if args.split == "challenge":
            if __package__:
                from . import challenge
            else:
                import challenge
            cases = challenge.cases(paths[review.SNAPSHOT]/"demo_a.db",review.SNAPSHOT)
            status = dict(total=len(cases),approved=0,all_approved=False,source="synthetic challenge-01")
        else:
            status = review.summarize(cases)
        arms = ("structured",) if args.structured_only else ("basic_sql", "structured")
        jobs = [(c,arm) for i,c in enumerate(cases) if c["split"] == args.split
                for arm in (arms if i%2 else reversed(arms))]
        rows = []
        report = dict(model=cfg["model"], temperature=0, split=args.split, dataset_sha256=review.digest(cases),
                      generated_at=datetime.now(timezone.utc).isoformat(), review=status,
                      planned=len(jobs), rows=rows)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with ProcessPoolExecutor(max_workers=4) as pool:
            while jobs:
                batch = jobs[:1 if not rows else 4]
                jobs = jobs[len(batch):]
                futures = [pool.submit(evaluate,c,a,meter,paths) for c,a in batch]
                rows.extend(f.result() for f in futures)
                report["summary"] = {a:summarize([r for r in rows if r["arm"]==a]) for a in arms}
                args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                if any(r.get("error") in ("MODEL_AUTH","MODEL_BALANCE","MODEL_CONFIG","MODEL_RATE_LIMIT","BUDGET")
                       for r in rows) or (len(rows)==1 and rows[0].get("error","").startswith("MODEL_")):
                    raise SystemExit(rows[-1].get("error","Stopped after service error"))
        print(json.dumps(report["summary"],ensure_ascii=False))


if __name__ == "__main__":
    main()
