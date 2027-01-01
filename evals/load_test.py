"""Measure a disposable DataAgent instance through its real HTTP and SSE routes."""
import argparse
import json
import math
import os
import platform
import secrets
import socket
import sqlite3
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, closing
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from uuid import uuid4

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parent
BASE = "/api/v1/workspaces/workspace-a"
USERS = 5
SNAPSHOT = "demo-a-2026h1-v1"
# Each round exercises all five queries. Rotate them across independent sessions.
CASES = (
    ("2026年6月各渠道销售额排名", ["channel", "paid_gmv"], 3),
    ("2026年第二季度华东地区订单数", ["paid_orders"], 1),
    ("2026年上半年每月销售额趋势", ["month", "paid_gmv"], 6),
    ("2026年5月各品类销售件数", ["category", "units"], 5),
    ("2026年6月各地区退款额", ["region", "refund_amount"], 4),
)
TARGETS = {"submit_ms": 1000, "end_to_end_ms": 30000}


class BenchmarkError(Exception):
    """Only fixed, non-sensitive reason codes are included in reports."""


def timings(values):
    ordered = sorted(values)
    return {
        "count": len(ordered),
        **{name: round(ordered[math.ceil(p * len(ordered)) - 1], 3) if ordered else None
           for name, p in [("p50", .5), ("p95", .95), ("max", 1)]},
    }


def consume_events(lines, run_id):
    """Validate the actual DataAgent SSE wire format, including ordering and scope."""
    seq = 0
    fields = {}
    stages = set()
    for line in lines:
        if line.startswith(":"):  # heartbeat
            continue
        if line:
            key, _, value = line.partition(":")
            fields[key] = value.lstrip()
            continue
        if not fields:
            continue
        seq += 1
        payload = json.loads(fields["data"])
        kind = fields["event"]
        if fields.get("id") != str(seq) or payload.get("run_id") != run_id:
            raise BenchmarkError("SSE_SEQUENCE_OR_RUN")
        if seq == 1 and kind != "queued":
            raise BenchmarkError("SSE_MISSING_QUEUE")
        if kind == "stage":
            stages.add(payload["stage"])
        if kind == "terminal":
            if payload.get("status") != "SUCCEEDED" or not payload.get("result_available"):
                raise BenchmarkError("RUN_UNSUCCESSFUL")
            if not {"interpret", "execute", "visualize"} <= stages:
                raise BenchmarkError("SSE_MISSING_STAGE")
            return seq
        fields.clear()
    raise BenchmarkError("SSE_NO_TERMINAL")


def check_http(response, expected):
    if response.status_code != expected:
        raise BenchmarkError(f"HTTP_{response.status_code}")


def measure(client, cid, user, number, barrier):
    index = (user + number) % len(CASES)
    question, columns, expected_rows = CASES[index]
    sample = {"round": number + 1, "user": user + 1, "case": index + 1}
    step = "submit"
    try:
        barrier.wait(timeout=10)
        start = time.perf_counter()
        response = client.post(f"{BASE}/conversations/{cid}/runs",
                               headers={"Idempotency-Key": str(uuid4())},
                               json={"question": question})
        check_http(response, 202)
        rid = response.json()["run_id"]
        sample.update(run_id=rid, submit_ms=(time.perf_counter() - start) * 1000)
        step = "sse"
        stream_start = time.perf_counter()
        with client.stream("GET", f"{BASE}/runs/{rid}/events") as stream:
            check_http(stream, 200)
            if not stream.headers.get("content-type", "").startswith("text/event-stream"):
                raise BenchmarkError("SSE_CONTENT_TYPE")
            sample["events"] = consume_events(stream.iter_lines(), rid)
        result_start = time.perf_counter()
        sample["sse_ms"] = (result_start - stream_start) * 1000
        step = "result"
        response = client.get(f"{BASE}/runs/{rid}/result")
        check_http(response, 200)
        result = response.json()
        if (result["run_id"] != rid or result["snapshot_id"] != SNAPSHOT
                or [c["key"] for c in result["columns"]] != columns
                or result["row_count"] != expected_rows or len(result["rows"]) != expected_rows):
            raise BenchmarkError("RESULT_MISMATCH")
        end = time.perf_counter()
        sample.update(sql_ms=result["query"]["duration_ms"], result_ms=(end - result_start) * 1000,
                      end_to_end_ms=(end - start) * 1000)
    except Exception as exc:
        code = str(exc) if isinstance(exc, BenchmarkError) else type(exc).__name__
        sample.update(failed_step=step, error=code)
    return sample


def collect_traces(db, samples):
    """Read the isolated application's own persisted timestamps after the timed window."""
    for row in samples:
        if "error" in row:
            continue
        rid = row["run_id"]
        stamps = db.execute("SELECT created_at, started_at, finished_at FROM runs WHERE id = ?",
                            (rid,)).fetchone()
        spans = dict(db.execute(
            "SELECT node, SUM(elapsed_ms) FROM trace_spans WHERE run_id = ? GROUP BY node", (rid,)))
        if not stamps or not all(stamps) or not {"interpret", "execute"} <= spans.keys():
            row.update(failed_step="trace", error="INCOMPLETE_TRACE")
            continue
        created, started, finished = map(datetime.fromisoformat, stamps)
        row.update(queue_ms=(started - created).total_seconds() * 1000,
                   worker_ms=(finished - started).total_seconds() * 1000,
                   interpret_ms=spans["interpret"], execute_ms=spans["execute"])


def summarize(samples, elapsed, rounds):
    passed = [row for row in samples if "error" not in row]
    failures = [{k: row[k] for k in ("round", "user", "case", "failed_step", "error")}
                for row in samples if "error" in row]
    latencies = {key: timings(row[key] for row in samples if key in row)
                 for key in ("submit_ms", "sse_ms", "result_ms", "end_to_end_ms", "queue_ms",
                             "worker_ms", "interpret_ms", "execute_ms", "sql_ms")}
    expected = USERS * rounds
    targets = {}
    for key, limit in TARGETS.items():
        stats = latencies[key]
        targets[key] = {"p95_limit_ms": limit, "passed": stats["count"] == expected
                        and stats["p95"] is not None and stats["p95"] <= limit}
    cases = []
    for index, (question, _, _) in enumerate(CASES, 1):
        rows = [row for row in passed if row["case"] == index]
        cases.append({"case": index, "question": question, "successful": len(rows),
                      "end_to_end_ms": timings(row["end_to_end_ms"] for row in rows)})
    return {
        "users": USERS, "rounds": rounds, "expected": expected, "attempted": len(samples),
        "successful": len(passed), "elapsed_s": round(elapsed, 3),
        "successful_runs_per_s": round(len(passed) / elapsed, 3),
        "complete_sse_streams": latencies["sse_ms"]["count"],
        "sse_events": sum(row.get("events", 0) for row in samples),
        "latencies": latencies, "targets": targets, "cases": cases,
        "passed": len(passed) == expected and all(t["passed"] for t in targets.values()),
        "failure_counts": dict(Counter(row["error"] for row in failures)), "failures": failures,
    }


def drive(origin, password, rounds):
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=USERS) as pool:
        sessions = []
        for user in range(USERS):
            client = stack.enter_context(httpx.Client(
                base_url=origin, headers={"Origin": origin}, trust_env=False, timeout=35))
            login = client.post("/api/v1/auth/login",
                                json={"email": f"load-{user}@test.invalid", "password": password})
            check_http(login, 200)
            client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
            response = client.post(f"{BASE}/conversations", json={"dataset_id": "dataset-a"})
            check_http(response, 201)
            sessions.append((client, response.json()["id"]))
        samples = []
        start = time.perf_counter()
        for number in range(rounds):
            barrier = threading.Barrier(USERS)
            tasks = [pool.submit(measure, client, cid, user, number, barrier)
                     for user, (client, cid) in enumerate(sessions)]
            samples.extend(task.result() for task in tasks)
        return samples, time.perf_counter() - start


@contextmanager
def serve_local(app, listener):
    server = uvicorn.Server(uvicorn.Config(app, lifespan="on", log_level="warning", access_log=False))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 90
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise BenchmarkError("STARTUP_FAILURE")
            time.sleep(.05)
        yield
    finally:
        server.should_exit = True
        thread.join(timeout=40)
        if thread.is_alive():
            raise BenchmarkError("SHUTDOWN_TIMEOUT")


def environment():
    packages = {}
    for name in ("fastapi", "uvicorn", "SQLAlchemy", "httpx", "sqlglot", "langgraph"):
        try:
            packages[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            packages[name] = None
    return {
        "os": platform.platform(), "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
        "cpu": platform.processor(), "logical_cpus": os.cpu_count(), "packages": packages,
        "provider": "mock", "snapshot": SNAPSHOT,
        "transport": "loopback HTTP / Uvicorn / SQLite / local worker pool",
    }


def run_isolated(tmp, rounds):
    # Import only after isolation. config.py otherwise initializes the project's .local at import.
    if "app.config" in sys.modules:
        raise BenchmarkError("USE_STANDALONE_PROCESS")
    sys.path.insert(0, str(ROOT.parent / "backend"))
    password = secrets.token_urlsafe(24)
    db_path = tmp / "benchmark.db"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        os.environ.update(DATAAGENT_LOCAL_DIR=str(tmp),
                          APP_DATABASE_URL="sqlite:///" + db_path.as_posix(), APP_ORIGIN=origin,
                          JWT_SIGNING_KEY=secrets.token_hex(32), DEMO_PASSWORD=password,
                          SECURE_COOKIE="false", LLM_PROVIDER="mock", LLM_API_KEY="",
                          LANGCHAIN_TRACING_V2="false", LANGSMITH_TRACING="false",
                          DEMO_A_READER_DSN="", DEMO_B_READER_DSN="", REDIS_BROKER_URL="")
        from app import config
        if not config.LOCAL or config.LOCAL_DIR != tmp.resolve():
            raise BenchmarkError("ISOLATION_FAILED")
        from app.main import app
        from app.models import Membership, Session, User, engine
        from app.runs import pool
        from app.security import ph

        try:
            with serve_local(app, listener):
                with Session.begin() as session:
                    for i in range(USERS):
                        user = User(email=f"load-{i}@test.invalid", password_hash=ph.hash(password))
                        session.add(user)
                        session.flush()
                        session.add(Membership(workspace_id="workspace-a", user_id=user.id, role="analyst"))
                samples, elapsed = drive(origin, password, rounds)
        finally:
            pool.shutdown(wait=True)
            engine.dispose()
    env = environment()
    with closing(sqlite3.connect(db_path)) as db:
        collect_traces(db, samples)
        env["model_calls"] = db.execute("SELECT count(*) FROM model_calls").fetchone()[0]
        env["distinct_users"] = db.execute("SELECT count(DISTINCT user_id) FROM runs").fetchone()[0]
    with closing(sqlite3.connect(tmp / "demo_a.db")) as analytics:
        env["paid_items"] = analytics.execute("SELECT count(*) FROM paid_items").fetchone()[0]
        env["refunds"] = analytics.execute("SELECT count(*) FROM refunds").fetchone()[0]
    report = summarize(samples, elapsed, rounds)
    report["passed"] &= env["distinct_users"] == USERS and env["model_calls"] == 0
    return {"recorded_utc": datetime.now(timezone.utc).isoformat(), "environment": env, **report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", default=8, type=int, choices=range(1, 11))
    parser.add_argument("--output", type=Path, default=ROOT / "load-report.json")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="dataagent-load-") as tmp:
        report = run_isolated(Path(tmp), args.rounds)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{report['successful']}/{report['expected']} successful, "
          f"{report['successful_runs_per_s']} runs/s, "
          f"submit P95 {report['latencies']['submit_ms']['p95']} ms, "
          f"end-to-end P95 {report['latencies']['end_to_end_ms']['p95']} ms, "
          f"passed={report['passed']}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
