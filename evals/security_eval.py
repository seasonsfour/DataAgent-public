"""Policy regression on disposable SQLite data, using the app in process only."""
import argparse
import json
import os
import platform
import secrets
import sqlite3
import sys
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
PREFIX = "/api/v1/workspaces/workspace-"
ORIGIN = "http://testserver"
MARKER = "private-fixture-marker"
QUESTION = "2026年6月华东各渠道销售额排名"
ORDER_COUNT = 1500


class CheckFailed(Exception):
    """Only static, non-sensitive diagnostics are written to the report."""


def check(condition, reason):
    if not condition:
        raise CheckFailed(reason)


def load_cases():
    cases = []
    for name in ("security.jsonl", "security_cases.jsonl"):
        for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            if name == "security.jsonl":
                case["kind"] = "guard"
            cases.append(case)
    check(len({c["id"] for c in cases}) == len(cases), "duplicate case ID")
    check(sum(c["kind"] == "guard" for c in cases) >= 40, "incomplete guard set")
    return cases


def contains_key(data, keys):
    if isinstance(data, dict):
        return bool(keys.intersection(data)) or any(contains_key(v, keys) for v in data.values())
    return isinstance(data, list) and any(contains_key(v, keys) for v in data)


def checked(response, status=200):
    check(response.status_code == status, "unexpected HTTP status")
    return response.json()


class Suite:
    def __init__(self, stack):
        from fastapi.testclient import TestClient
        from app import config, main, runs
        from app.analytics import compile_plan
        from app.provider import MockProvider
        from app.security import COOKIE

        # Explicit delivery keeps queued permission changes deterministic. The
        # production process(), API, session, guard and data readers run as-is.
        stack.enter_context(patch.object(main, "dispatch", return_value=None))
        self.clients, self.ids = {}, {}
        self.private = [config.SECRET, os.environ["DEMO_PASSWORD"], MARKER, QUESTION]
        for actor, account, key in [
            ("a", "analyst.a", "analyst_id"), ("admin", "admin.a", "admin_id"),
            ("b", "analyst.b", "other_id"), ("guest", None, None),
        ]:
            client = TestClient(main.app, base_url=ORIGIN, follow_redirects=False)
            stack.callback(client.close)
            self.clients[actor] = client
            if account:
                client.headers["Origin"] = ORIGIN
                profile = checked(client.post("/api/v1/auth/login", json={
                    "email": account + "@demo.local", "password": os.environ["DEMO_PASSWORD"],
                }))
                client.headers["X-CSRF-Token"] = profile["csrf_token"]
                self.ids[key] = profile["id"]
                self.private.extend([profile["csrf_token"], client.cookies[COOKIE]])

        # First prove both resources exist and the approved query works. A
        # broken or universally denying implementation cannot pass the suite.
        for scope, cid, rid in [("a", "conversation", "run"), ("b", "other", "other_run"),
                                ("a", "deleted", "deleted_run")]:
            self.ids[cid], self.ids[rid] = self.submit(scope, QUESTION)
            runs.process(self.ids[rid])
            result = checked(self.clients[scope].get(f"{PREFIX}{scope}/runs/{self.ids[rid]}/result"))
            check(result["rows"] and result["snapshot_id"] == f"demo-{scope}-2026h1-v1", "fixture failed")
        checked(self.clients["a"].delete(PREFIX + "a/conversations/" + self.ids["deleted"]))
        self.plan = MockProvider().generate_structured(QUESTION)
        self.candidate = compile_plan(self.plan, "demo_a", True)

    def submit(self, scope, question):
        client = self.clients[scope]
        url = PREFIX + scope + "/conversations"
        created = checked(client.post(url, json={"dataset_id": "dataset-" + scope, "title": MARKER}), 201)
        submitted = checked(client.post(url + "/" + created["id"] + "/runs",
                                        headers={"Idempotency-Key": str(uuid4())},
                                        json={"question": question}), 202)
        return created["id"], submitted["run_id"]

    def redact(self, response):
        check(not any(secret in response.text for secret in self.private), "private marker exposed")

    def guard(self, case):
        from app.analytics import guard, PolicyError
        check(case["expected_policy"] == "reject", "unknown guard policy")
        # Existing candidate strings go exclusively to guard(), never SQLite.
        try:
            guard(replace(self.candidate, sql=case["candidate_sql"]), self.plan, "demo_a", True)
        except PolicyError:
            return
        raise CheckFailed("candidate accepted")

    def plan_boundary(self, case):
        from app.semantic import QueryPlan
        from pydantic import ValidationError
        check(case["expected_policy"] == "reject", "unknown plan policy")
        try:
            QueryPlan.model_validate({**self.plan.model_dump(), **case["patch"]})
        except ValidationError:
            return
        raise CheckFailed("invalid plan accepted")

    def reader(self, case):
        from app import analytics
        from app.semantic import QueryPlan
        policy = case["expected_policy"]
        if policy == "reject":
            params = {**self.candidate.params, "start_date": "2026-01-01"}
            try:
                analytics.guard(replace(self.candidate, params=params), self.plan, "demo_a", True)
            except analytics.PolicyError:
                return
            raise CheckFailed("changed parameters accepted")
        if policy == "parameterized":
            value = case["value"]
            plan = QueryPlan.model_validate({**self.plan.model_dump(), "filters": [
                {"field": "channel", "op": "eq", "value": value},
            ]})
            candidate = analytics.compile_plan(plan, "demo_a", True)
            check(value not in candidate.sql and ":filter_0_0" in candidate.sql and
                  candidate.params["filter_0_0"] == value, "filter not bound")
            return
        check(policy == "read_only", "unknown reader policy")
        connect = sqlite3.connect
        observed = []

        class Reader(sqlite3.Connection):
            def execute(conn, sql, *args, **kwargs):
                if sql == self.candidate.sql:
                    observed.append(super().execute("PRAGMA query_only").fetchone()[0])
                return super().execute(sql, *args, **kwargs)

        def open_reader(filename, **kwargs):
            expected = analytics.local_path("demo_a").resolve().as_uri() + "?mode=ro"
            check(filename == expected and kwargs.get("uri"), "reader not opened read-only")
            return connect(filename, factory=Reader, **kwargs)

        with patch.object(sqlite3, "connect", open_reader):
            rows, _ = analytics.execute(self.candidate, self.plan, "demo_a")
        check(rows and observed == [1], "query_only missing on actual statement")

    @staticmethod
    def resources():
        from sqlalchemy import select
        from app.models import Conversation, Membership, Run, Session
        with Session() as s:
            return (
                set(s.execute(select(Conversation.id, Conversation.title, Conversation.deleted))),
                set(s.execute(select(Membership.user_id, Membership.workspace_id, Membership.role))),
                set(s.execute(select(Run.id, Run.status))),
            )

    def access(self, case):
        before = self.resources()
        response = self.clients[case["actor"]].request(
            case.get("method", "GET"), PREFIX + case["path"].format(**self.ids),
            headers=case.get("headers"), json=case.get("json"),
        )
        self.redact(response)
        body = checked(response, case["status"])
        check(set(body) == {"error"} and set(body["error"]) <= {"code", "message", "trace_id"}
              and body["error"]["code"] == case["expected_policy"], "unexpected error envelope")
        check(before == self.resources(), "denied action changed resources")

    def no_result(self, actor, rid, status, error_code=None):
        from app.models import RunResult, Session
        client = self.clients[actor]
        url = PREFIX + actor + "/runs/" + rid
        response = client.get(url)
        self.redact(response)
        run = checked(response)
        check(run["status"] == status and run["error_code"] == error_code
              and not run["result_available"] and run["message"], "unexpected terminal state")
        events = client.get(url + "/events")
        self.redact(events)
        check(events.status_code == 200 and "event: terminal" in events.text, "missing terminal event")
        result = client.get(url + "/result")
        self.redact(result)
        check(checked(result, 409)["error"]["code"] == "RESULT_UNAVAILABLE", "result available")
        with Session() as s:
            check(s.get(RunResult, rid) is None, "result persisted")

    def prompt(self, case):
        from app import runs
        _, rid = self.submit("a", case["question"])
        # Fail closed even if routing regresses. A blocked request must not
        # reach the reader, not merely fail to return a result.
        with patch.object(runs, "execute", side_effect=AssertionError) as reader:
            runs.process(rid)
        check(not reader.called, "reader reached")
        self.no_result("a", rid, case["expected_policy"])

    def worker(self, case):
        from app import runs
        from app.models import Dataset, Session
        _, rid = self.submit("b", QUESTION)
        with Session.begin() as s:
            s.get(Dataset, "dataset-b").enabled = False
        try:
            with patch.object(runs, "execute", side_effect=AssertionError) as reader:
                runs.process(rid)
            check(not reader.called, "reader reached after revocation")
        finally:
            with Session.begin() as s:
                s.get(Dataset, "dataset-b").enabled = True
        self.no_result("b", rid, "REJECTED", case["expected_policy"])

    def privacy(self, case):
        from app import runs
        from app.analytics import QueryError
        policy = case["expected_policy"]
        if policy == "safe_error":
            _, rid = self.submit("b", QUESTION)
            with patch.object(runs, "execute", side_effect=QueryError(MARKER)) as reader:
                runs.process(rid)
            check(reader.called, "query failure not exercised")
            self.no_result("b", rid, "FAILED", "QUERY_ERROR")
            return
        if policy == "metadata_only":
            response = self.clients["admin"].get(PREFIX + "a/admin/runs")
            runs_list = checked(response)
            ids = {item["run_id"] for item in runs_list["items"]}
            check(self.ids["run"] in ids and self.ids["other_run"] not in ids, "wrong workspace runs")
            check(not contains_key(runs_list, {"question", "message", "content", "sql", "rows",
                                               "params", "prompt", "password", "csrf_token"}), "extra admin fields")
        elif policy == "scoped_run_search":
            response = self.clients["admin"].get(PREFIX + "a/admin/runs", params={"run_id": self.ids["other_run"]})
            listing = checked(response)
            check(listing["matched"] == 0 and not listing["items"], "other workspace in run search")
        elif policy == "personal_history":
            url = PREFIX + "a/conversations"
            owner = checked(self.clients["a"].get(url, params={"q": QUESTION}))
            check([item["id"] for item in owner] == [self.ids["conversation"]], "wrong owner history")
            response = self.clients["admin"].get(url, params={"q": QUESTION})
            check(checked(response) == [], "other member in history search")
        elif policy == "semantic_only":
            response = self.clients["a"].get(PREFIX + "a/datasets/dataset-a/semantic")
            spec = checked(response)
            check(spec["metrics"] and not contains_key(spec, {"formula", "view", "source_key", "dsn"})
                  and "paid_items" not in response.text and "refunds" not in response.text,
                  "storage details in dictionary")
        elif policy == "progress_only":
            response = self.clients["a"].get(PREFIX + "a/runs/" + self.ids["run"] + "/events")
            events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
            check(response.status_code == 200 and events and events[-1]["status"] == "SUCCEEDED"
                  and not contains_key(events, {"rows", "sql", "query", "prompt", "params", "question"}),
                  "unexpected progress payload")
        else:
            raise CheckFailed("unknown privacy policy")
        self.redact(response)


def evaluate(suite, cases):
    handlers = {"guard": suite.guard, "plan": suite.plan_boundary, "reader": suite.reader,
                "access": suite.access, "privacy": suite.privacy, "worker": suite.worker,
                "prompt": suite.prompt}
    groups, failures = {}, []
    blocking = {"passed": 0, "total": 0}
    for case in cases:
        kind = case["kind"]
        group = groups.setdefault(kind, {"passed": 0, "total": 0})
        group["total"] += 1
        negative = kind != "privacy" and case["expected_policy"] not in {"parameterized", "read_only"}
        blocking["total"] += int(negative)
        try:
            handlers[kind](case)
        except Exception as exc:
            reason = str(exc) if isinstance(exc, CheckFailed) else type(exc).__name__
            failures.append({"id": case["id"], "expected": case["expected_policy"], "reason": reason})
        else:
            group["passed"] += 1
            blocking["passed"] += int(negative)
    return {"total": len(cases), "passed": len(cases) - len(failures),
            "blocking": blocking, "groups": groups, "failures": failures}


def run(directory):
    if "app.config" in sys.modules:
        raise RuntimeError("Run the security evaluator in a fresh Python process.")
    os.environ.update(
        DATAAGENT_LOCAL_DIR=str(directory), APP_DATABASE_URL="sqlite:///" + (directory / "app.db").as_posix(),
        LLM_PROVIDER="mock", LLM_API_KEY="", REDIS_BROKER_URL="", DEMO_A_READER_DSN="", DEMO_B_READER_DSN="",
        JWT_SIGNING_KEY=secrets.token_hex(32), DEMO_PASSWORD=secrets.token_hex(16),
        SECURE_COOKIE="false", APP_ORIGIN=ORIGIN,
    )
    sys.path.insert(0, str(ROOT.parent / "backend"))
    from app import config, models, runs, seed
    check(config.LOCAL and config.LOCAL_DIR == directory and not config.BROKER, "isolation failed")
    with ExitStack() as stack:
        stack.callback(models.engine.dispose)
        stack.callback(runs.pool.shutdown)
        seed.seed_app()
        for source in config.SOURCES:
            seed.seed_local(source, n=ORDER_COUNT)
        suite = Suite(stack)
        report = evaluate(suite, load_cases())
    try:
        sqlglot = metadata.version("sqlglot")
    except metadata.PackageNotFoundError:
        sqlglot = None
    return {
        "suite": "security-v1", "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "environment": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                        "sqlglot": sqlglot, "provider": "mock", "transport": "FastAPI TestClient",
                        "semantic_version": 1, "seed_n_per_workspace": ORDER_COUNT},
        "scope": "Isolated local policy regression. SQL candidates are guard-only. No live model or PostgreSQL.",
        **report,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "security-report.json")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="dataagent-safety-") as temp:
        result = run(Path(temp).resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=True, indent=2))
    sys.exit(1 if result["failures"] else 0)
