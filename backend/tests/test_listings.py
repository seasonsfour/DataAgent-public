"""HTTP regressions for filtered personal history and the workspace console."""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import main, models as db
from app.security import COOKIE, new_session


BASE = "/api/v1/workspaces/a"
HISTORY = BASE + "/conversations"
ADMIN = BASE + "/admin/runs"
START = datetime(2026, 1, 1)


def add_run(s, cid, rid, moment, state, question, wait=None, duration=None, error=None):
    conv = s.get(db.Conversation, cid)
    created = START + timedelta(seconds=moment)
    started = created + timedelta(milliseconds=wait) if wait is not None else None
    finished = started + timedelta(milliseconds=duration) if duration is not None else None
    s.add(db.Run(id=rid, workspace_id=conv.workspace_id, dataset_id=conv.dataset_id, user_id=conv.user_id,
                 conversation_id=cid, semantic_version=1, snapshot_id="demo", status=state, question=question,
                 message="private-response", error_code=error, created_at=created, started_at=started,
                 finished_at=finished, idempotency_key=db.uid(), input_hash="private-hash"))
    s.flush()
    # Identical timestamps exercise the tie-breaker for the message cursor.
    for i, text in enumerate([question, "private-response"] if finished else [question]):
        s.add(db.Message(id=f"{rid}-{i}", conversation_id=cid, run_id=rid, created_at=created,
                         role="assistant" if i else "user", content=text))


def seed(s):
    for wid in ("a", "b"):
        s.add(db.Workspace(id=wid, name=wid))
    for name in ("owner", "admin", "other"):
        s.add(db.User(id=name, email=f"{name}@test.local", password_hash="unused"))
    s.flush()
    for name, wid in [("owner", "a"), ("admin", "a"), ("other", "b")]:
        role = "admin" if name == "admin" else "analyst"
        s.add(db.Membership(user_id=name, workspace_id=wid, role=role))
    for did, wid in [("ds-a", "a"), ("ds-b", "b"), ("disabled", "a")]:
        s.add(db.Dataset(id=did, workspace_id=wid, name=did, source_key=f"demo_{wid}",
                         snapshot_id="demo", date_min="2026-01-01", date_max="2026-06-30",
                         enabled=did != "disabled"))
    s.flush()
    for i, (cid, user, title) in enumerate([
        ("old", "owner", "渠道回顾"), ("active", "owner", "当日分析"),
        ("empty", "owner", "库存"), ("regular", "owner", "销售_汇总"),
        ("private", "admin", "其他成员"), ("outside", "other", "其他空间"),
        ("disabled", "owner", "停用数据集"), ("deleted", "owner", "已删除"),
    ]):
        wid = "b" if user == "other" else "a"
        s.add(db.Conversation(id=cid, user_id=user, title=title, workspace_id=wid,
                              dataset_id="disabled" if cid == "disabled" else "ds-" + wid,
                              deleted=cid == "deleted", created_at=START + timedelta(seconds=i)))
    s.flush()
    add_run(s, "old", "alpha-01", 1, "SUCCEEDED", "历史问题 50%", 10, 100)
    add_run(s, "regular", "beta-01", 3, "SUCCEEDED", "区域销售额", 20, 200)
    add_run(s, "active", "wait-01", 4, "QUEUED", "排队中")
    add_run(s, "old", "alpha-02", 5, "FAILED", "新的追问", 50, 300, "QUERY_ERROR")
    add_run(s, "private", "gamma-01", 6, "REJECTED", "private-admin-question", 70, 400, "SQL_POLICY")
    add_run(s, "outside", "foreign-01", 7, "FAILED", "private-foreign-question", 100, 1000, "QUERY_ERROR")
    for i, (rid, tokens_in, tokens_out, cost) in enumerate([
        ("alpha-01", 10, 4, 7), ("alpha-01", 2, 3, 6),
        ("alpha-02", None, None, 12), ("foreign-01", 200, 80, 1500),
    ]):
        s.add(db.ModelCall(run_id=rid, model="test-model", input_tokens=tokens_in,
                           output_tokens=tokens_out, cost_micro_usd=cost,
                           status="unknown" if tokens_in is None else "completed",
                           created_at=START + timedelta(seconds=i)))
    for attempt, node in [(2, "context"), (1, "execute"), (1, "validate")]:
        s.add(db.TraceSpan(run_id="alpha-01", attempt=attempt, node=node, elapsed_ms=1, status="ok"))


@pytest.fixture
def clients(monkeypatch, tmp_path):
    # Bind both read-only and write_session() calls to a fresh database. Issue
    # authenticated cookies directly, leaving the module login limiter alone.
    engine = create_engine("sqlite:///" + (tmp_path / "listings.db").as_posix())
    session = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db, "Session", session)
    monkeypatch.setattr(main, "Session", session)
    db.Base.metadata.create_all(engine)
    clients = []
    try:
        with session.begin() as s:
            seed(s)
            for user_id in ("owner", "admin"):
                token, csrf = new_session(s, s.get(db.User, user_id))
                client = TestClient(main.app, headers={"Origin": "http://localhost:8000", "X-CSRF-Token": csrf})
                client.cookies.set(COOKIE, token)
                clients.append(client)
        yield clients
    finally:
        for client in clients:
            client.close()
        engine.dispose()


def get(client, path, **params):
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def ids(rows):
    return [row["id"] for row in rows]


def test_workspace_audit_is_scoped_and_redacted(clients):
    owner, admin = clients
    path = BASE+"/admin/audit"
    assert owner.get(path).status_code == 403
    assert admin.get("/api/v1/workspaces/b/admin/audit").status_code == 404
    response = owner.patch(HISTORY+"/old",json={"title":"private-title"})
    assert response.status_code == 200
    trace = response.headers["X-Trace-ID"]
    with db.Session.begin() as s:
        for wid in ("a","b"):
            s.add(db.AuditLog(action="run.retry",outcome="alert",workspace_id=wid,
                              target_id="run-"+wid,trace_id="known",code="LEASE_EXPIRED"))
    rows = get(admin,path,trace_id=trace)
    assert len(rows)==1 and rows[0]["target_id"]=="old" and rows[0]["action"]=="conversation.rename"
    assert "private-title" not in str(rows)
    alerts = get(admin,path,alerts="true")
    assert [a["target_id"] for a in alerts]==["run-a"]
    assert get(admin,path,alerts="true",trace_id=trace)==[]


def test_history_activity_and_search(clients):
    owner, admin = clients
    rows = get(owner, HISTORY)
    assert ids(rows) == ["old", "active", "regular", "empty"]
    assert get(owner, HISTORY, limit=2) + get(owner, HISTORY, offset=2) == rows
    assert rows[0]["updated_at"] > rows[1]["updated_at"] and rows[0]["turns"] == 2
    assert rows[0]["last_status"] == "FAILED" and rows[0]["last_question"] == "新的追问"
    assert rows[-1]["last_status"] is None and rows[-1]["turns"] == 0
    for q in ("历史问题", "  渠道  ", "%", "新的追问"):
        assert get(owner, HISTORY, q=q) == rows[:1]
    assert ids(get(owner, HISTORY, q="_")) == ["regular"]
    assert ids(get(owner, HISTORY, status="SUCCEEDED")) == ["regular"]
    assert get(owner, HISTORY, q="历史问题", status="SUCCEEDED") == []
    assert ids(get(owner, HISTORY, status="ACTIVE", dataset_id="ds-a")) == ["active"]
    assert get(owner, HISTORY, dataset_id="ds-b") == []
    assert ids(get(admin, HISTORY)) == ["private"]
    assert get(owner, HISTORY, q="private") == []
    assert get(admin, HISTORY, q="历史问题") == []
    assert owner.get(HISTORY, params={"status": "UNKNOWN"}).status_code == 422


def test_rename_delete_and_owner_authorization(clients):
    owner, admin = clients
    url = HISTORY + "/old"
    assert admin.patch(url, json={"title": "其他人的名字"}).status_code == 404
    assert admin.delete(url).status_code == 404
    assert owner.patch(url, json={"title": "  春季复盘  "}).json()["title"] == "春季复盘"
    assert ids(get(owner, HISTORY, q="春季")) == ["old"]
    assert get(owner, HISTORY, q="渠道") == []
    assert owner.delete(url).status_code == 200
    assert get(owner, HISTORY, q="历史问题") == []
    for path in (url, url + "/messages", BASE + "/runs/alpha-01/result"):
        assert owner.get(path).status_code == 404
    assert owner.patch(url, json={"title": "新名称"}).status_code == 404
    with db.Session() as s:
        assert s.get(db.Conversation, "old").deleted


def test_message_cursor_stable_after_append_and_scoped(clients):
    owner, admin = clients
    path = HISTORY + "/old/messages"
    latest = get(owner, path, limit=2, latest=True)
    assert ids(latest) == ["alpha-02-0", "alpha-02-1"]
    with db.Session.begin() as s:
        add_run(s, "old", "alpha-03", 9, "SUCCEEDED", "追加追问", 1, 10)
    previous = get(owner, path, limit=2, before=latest[0]["id"])
    assert ids(previous) == ["alpha-01-0", "alpha-01-1"]
    assert get(owner, path, before="alpha-01-1") == previous[:1]
    assert get(owner, path, before="alpha-01-0") == []
    assert get(owner, path, limit=2, offset=2) == latest
    for anchor in ("missing", "beta-01-0", "gamma-01-0", "foreign-01-0"):
        assert owner.get(path, params={"before": anchor}).status_code == 404
    assert admin.get(path).status_code == 404


def test_cancel_from_restored_conversation(clients):
    owner, admin = clients
    url = BASE + "/runs/wait-01"
    assert admin.post(url + "/cancel").status_code == 404
    assert get(owner, HISTORY, status="ACTIVE")[0]["id"] == "active"
    for _ in range(2):
        response = owner.post(url + "/cancel")
        assert response.status_code == 200
        assert response.json()["status"] == "CANCELLED"
    assert get(owner, HISTORY, status="ACTIVE") == []
    assert ids(get(owner, HISTORY, status="CANCELLED")) == ["active"]
    messages = get(owner, HISTORY + "/active/messages", latest=True)
    assert [row["role"] for row in messages] == ["user", "assistant"]
    assert all(row["run"]["status"] == "CANCELLED" for row in messages)
    assert owner.get(url + "/result").status_code == 409
    assert owner.get(url + "/events").text.count("event: terminal") == 1


def test_admin_filters_pagination_and_scope(clients):
    owner, admin = clients
    assert owner.get(ADMIN).status_code == 403
    assert admin.get("/api/v1/workspaces/b/admin/runs").status_code == 404
    assert admin.get(ADMIN, params={"status": "UNKNOWN"}).status_code == 422
    report = get(admin, ADMIN)
    assert report["matched"] == report["total"] == 5
    assert report["counts"] == {"SUCCEEDED": 2, "FAILED": 1, "QUEUED": 1, "REJECTED": 1}
    assert report["errors"] == {"QUERY_ERROR": 1, "SQL_POLICY": 1}
    assert get(admin, ADMIN, limit=2, offset=2)["items"] == report["items"][2:4]
    for filters, expected in [
        ({"status": "ACTIVE"}, ["wait-01"]),
        ({"status": "SUCCEEDED"}, ["beta-01", "alpha-01"]),
        ({"error_code": "QUERY_ERROR"}, ["alpha-02"]),
        ({"run_id": "ALPHA-"}, ["alpha-02", "alpha-01"]),
        ({"run_id": "alpha", "status": "FAILED", "error_code": "QUERY_ERROR"}, ["alpha-02"]),
        ({"run_id": "foreign"}, []), ({"run_id": "%"}, []), ({"run_id": "_"}, []),
    ]:
        result = get(admin, ADMIN, **filters)
        assert result["matched"] == len(expected)
        assert [row["run_id"] for row in result["items"]] == expected
        for key in ("stats", "counts", "errors", "total"):
            assert result[key] == report[key]


def test_admin_metrics_and_metadata_only(clients):
    _, admin = clients
    response = admin.get(ADMIN)
    assert response.status_code == 200
    report = response.json()
    assert report["stats"] == {
        "sample_size": 4, "p50_ms": 200, "p95_ms": 400, "queue_p95_ms": 70,
        "success_rate": .5, "model_calls": 3, "tokens": None, "estimated_cost": 0.000025,
    }
    by_id = {row["run_id"]: row for row in report["items"]}
    row = by_id["alpha-01"]
    assert row["duration_ms"] == 100 and row["queue_ms"] == 10
    assert row["tokens"] == 19 and row["estimated_cost"] == pytest.approx(.000013)
    assert [call["input_tokens"] for call in row["calls"]] == [10, 2]
    assert [(s["attempt"], s["node"]) for s in row["spans"]] == [
        (1, "validate"), (1, "execute"), (2, "context"),
    ]
    assert by_id["alpha-02"]["tokens"] is None
    assert by_id["wait-01"]["duration_ms"] is None
    for marker in ("private-", "历史问题", "新的追问", "foreign-01", "@test.local"):
        assert marker not in response.text
    for item in report["items"]:
        assert {"question", "message", "content", "sql", "params", "user_id", "email"}.isdisjoint(item)
