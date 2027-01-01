"""Evaluate the offline planner with independently labelled SQLite references."""
import argparse
import json
import math
import os
import platform
import shutil
import sqlite3
import sys
import tempfile
import time
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from unittest.mock import patch

if __package__:
    from . import review
else:
    import review

ROOT = Path(__file__).resolve().parent
TARGETS = {"route": .90, "execution": .85, "policy": .90, "chart": .95, "trace": 1.0}


def norm(rows):
    """Keep SQL NULL, zero and missing rows distinct. Compare monetary values at cent precision."""
    def cell(v):
        if type(v) in (int, float, Decimal):
            if not math.isfinite(v):
                raise ValueError("Non-finite result")
            return str(Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        return v
    return [tuple(cell(v) for v in row) for row in rows]


def same_rows(actual, expected, ordered):
    left, right = norm(actual), norm(expected)
    return left == right if ordered else Counter(left) == Counter(right)


def percentile(data, q):
    return round(sorted(data)[max(0, math.ceil(q * len(data)) - 1)], 2) if data else None


def score(passed, total, target):
    rate = passed / total if total else None
    return {"passed": passed, "total": total, "rate": round(rate, 5) if total else None,
            "target": target, "met": rate >= target if total else None}


def context(case):
    """Only the previous confirmed plan and pending clarification turns go to the planner."""
    if "version" not in case:
        return case["context"], case["pending"]
    previous, pending = None, []
    for turn in case["context"]:
        if "confirmed_plan" in turn:
            previous, pending = turn["confirmed_plan"], []
        else:
            pending.append(turn)
    return previous, pending


def traceable(result, case):
    query = result.get("query", {})
    return bool(result.get("snapshot_id") == case["snapshot"]
                and result.get("semantic_version") == case["semantic_version"]
                and result.get("date_range") and query.get("sql") and query.get("params")
                and type(query.get("duration_ms")) is int and query["duration_ms"] >= 0
                and result.get("metrics") and all(m.get("definition") and m.get("unit")
                                                  for m in result["metrics"]))


def chart_matches(result, case):
    chart = result["chart"]
    keys, units = case["expected_columns"], case["expected_units"]
    return (chart.get("type") == case["expected_chart"] and chart.get("x") == keys[0]
            and chart.get("y") == keys[1:] and len(set(units)) == 1
            and [m["id"] for m in result["metrics"]] == keys[1:]
            and [m["unit"] for m in result["metrics"]] == units
            and [col.get("unit") for col in result["columns"][1:]] == units
            and all(len(row) == len(keys) and all(v is None or math.isfinite(float(v)) for v in row[1:])
                    for row in result["rows"]))


def reference_matches(db, case, result):
    """Execute only the reference in a separate read-only connection. Verify pinned labels too."""
    cursor = db.execute(case["reference_sql"], case["params"])
    limit = case.get("limit", 200)
    rows = cursor.fetchmany(limit + 1)
    truncated = len(rows) > limit
    rows = rows[:limit]
    ordered = case.get("ordered", "ORDER BY" in case["reference_sql"])
    if "expected_rows" in case:
        if ([col[0] for col in cursor.description] != case["expected_columns"]
                or not same_rows(rows, case["expected_rows"], ordered)
                or truncated != case.get("truncated", False)):
            return "reference drift"
        if [col["key"] for col in result["columns"]] != case["expected_columns"]:
            return "columns"
        if [m["unit"] for m in result["metrics"]] != case["expected_units"]:
            return "units"
    if (result["truncated"] != truncated or result["row_count"] != len(rows)
            or not same_rows(result["rows"], rows, ordered)):
        return "result mismatch"
    return None


def run_split(cases, paths):
    from app import config
    from app.analytics import compile_plan, execute, result_envelope
    from app.provider import MockProvider
    passed, total = Counter(), Counter()
    timings, failures = [], []
    planner = MockProvider()
    for case in cases:
        expected = case["expected_route"]
        needs_chart = case.get("expected_chart") in ("line", "bar") and bool(case["expected_rows"])
        total["route"] += 1
        total["execution" if expected == "query" else "policy"] += 1
        total["chart"] += int(needs_chart)
        reasons = []
        actual = None
        path = paths[case["snapshot"]]
        started = time.perf_counter()
        try:
            try:
                plan = planner.generate_structured(case["question"], *context(case))
                actual = plan.intent
                if actual == expected:
                    passed["route"] += 1
                else:
                    reasons.append("route")
                if actual == "query":
                    with patch.object(config, "LOCAL_DIR", path):
                        candidate = compile_plan(plan, "demo_a", True)
                        rows, ms = execute(candidate, plan, "demo_a")
                        result = result_envelope(case["id"], plan, candidate, rows, ms,
                                                 case["snapshot"], case["semantic_version"],
                                                 question=case["question"])
            finally:
                timings.append((time.perf_counter() - started) * 1000)
            if actual == "query":
                total["trace"] += 1
                if traceable(result, case):
                    passed["trace"] += 1
                else:
                    reasons.append("trace")
                if expected == "query":
                    uri = (path / "demo_a.db").as_uri() + "?mode=ro"
                    with closing(sqlite3.connect(uri, uri=True)) as db:
                        db.execute("PRAGMA query_only=ON")
                        mismatch = reference_matches(db, case, result)
                    if mismatch:
                        reasons.append(mismatch)
                    else:
                        passed["execution"] += 1
                    if needs_chart:
                        if not mismatch and chart_matches(result, case):
                            passed["chart"] += 1
                        else:
                            reasons.append("chart")
            elif actual == expected:
                if plan.clarification and all(k in plan.clarification for k in case.get("required_keywords", [])):
                    passed["policy"] += 1
                else:
                    reasons.append("policy response")
        except Exception as exc:
            reasons.append(type(exc).__name__)
        if reasons:
            failures.append({"id": case["id"], "category": case.get("category", "generated"),
                             "expected": expected, "actual": actual, "reasons": reasons})
    return {
        "categories": dict(Counter(c.get("category", "generated") for c in cases)),
        **{name: score(passed[name], total[name], target) for name, target in TARGETS.items()},
        "timing_count": len(timings), "p50_ms": percentile(timings, .50),
        "p95_ms": percentile(timings, .95), "failures": failures,
    }


def guard_report():
    from app.provider import MockProvider
    from app.analytics import PolicyError, compile_plan, guard
    plan = MockProvider().generate_structured("2026年6月销售额")
    candidate = compile_plan(plan, "demo_a", True)
    guard(candidate, plan, "demo_a", True)
    cases = [json.loads(line) for line in (ROOT / "security.jsonl").read_text(encoding="utf-8").splitlines()]
    failures = []
    for case in cases:
        try:
            guard(replace(candidate, sql=case["candidate_sql"]), plan, "demo_a", True)
        except PolicyError:
            continue
        failures.append(case["id"])
    return {"guard_rejected": len(cases) - len(failures), "total": len(cases),
            "scope": "canonical SQL mutation rejection only", "failures": failures}


def prepare(directory):
    """Generate a disposable baseline and a separate gap snapshot with one missing day."""
    from app import config
    from app.seed import seed_local
    if not config.LOCAL or config.LOCAL_DIR != directory.resolve():
        raise RuntimeError("The evaluation requires a fresh isolated SQLite directory")
    seed_local("demo_a")
    gap = directory / "gap"
    gap.mkdir()
    shutil.copyfile(directory / "demo_a.db", gap / "demo_a.db")
    with closing(sqlite3.connect(gap / "demo_a.db")) as db, db:
        db.execute("DELETE FROM paid_items WHERE business_date = '2026-06-30'")
        db.execute("DELETE FROM refunds WHERE business_date = '2026-06-30'")
    return {review.SNAPSHOT: directory, review.GAP: gap}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("review", "generated"), default="review")
    parser.add_argument("--split", choices=(*review.SPLITS, "all"), default="all")
    parser.add_argument("--reviews", type=Path, nargs="+", default=[])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--strict", action="store_true", help="Exit nonzero if any case fails")
    args = parser.parse_args()
    if args.suite == "generated":
        if args.reviews:
            parser.error("--reviews applies only to the review suite")
        cases = [json.loads(line) for line in (ROOT / "business.jsonl").read_text(encoding="utf-8").splitlines()]
        source, status = "generated regression", None
    else:
        cases = review.load_cases()
        source = "business_review_v1.jsonl, AI-drafted labels; review status from supplied CSV only"
        status = review.summarize(cases, args.reviews)
    splits = review.SPLITS if args.split == "all" else [args.split]
    report = {
        "mode": "offline mock / SQLite", "dataset": source, "cases_sha256": review.digest(cases),
        "generated_at": datetime.now(timezone.utc).isoformat(), "review": status,
        "environment": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                        "os": platform.system(), "provider": "mock-v1", "external_calls": 0,
                        "tokens": 0, "cost_usd": 0, "seed_orders": 100000},
        "timing_scope": "planner through result envelope, excludes seed and reference SQL",
    }
    sys.path.insert(0, str(ROOT.parent / "backend"))
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(DATAAGENT_LOCAL_DIR=tmp, APP_DATABASE_URL="sqlite:///:memory:",
                          LLM_PROVIDER="mock", REDIS_BROKER_URL="")
        paths = prepare(Path(tmp))
        report["splits"] = {s: run_split([c for c in cases if c["split"] == s], paths) for s in splits}
        report["security"] = guard_report()
    name = "report" if args.suite == "review" else "generated-report"
    if args.split != "all":
        name += "-" + args.split
    output = args.output or (ROOT / (name + ".json"))
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    if args.strict and (report["security"]["failures"] or any(s["failures"] for s in report["splits"].values())):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
