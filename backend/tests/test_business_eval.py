import base64
import csv
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

import pytest
from app.provider import MockProvider
from app.semantic import QueryPlan

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from evals import review, run


def test_fixture_is_stratified_and_followups_have_context():
    cases = review.load_cases()
    assert Counter(c["split"] for c in cases) == {"dev": 60, "holdout": 60}
    assert Counter(c["expected_route"] for c in cases) == {"query": 99, "clarify": 10, "unsupported": 11}
    assert sum(c.get("expected_rows") == [] for c in cases) == 4
    assert any(c.get("truncated") and len(c["expected_rows"]) == 200 for c in cases)
    for case in cases:
        for turn in case["context"]:
            if "confirmed_plan" in turn:
                assert QueryPlan.model_validate(turn["confirmed_plan"]).intent == "query"
    assert review.summarize(cases)["approved"] == 0


def test_multisets_preserve_multiplicity_and_missing_data():
    assert run.same_rows([[1], [2]], [[2], [1]], False)
    assert not run.same_rows([[1], [2]], [[2], [1]], True)
    assert not run.same_rows([[1], [1], [2]], [[1], [2], [2]], False)
    assert not run.same_rows([[None]], [[0]], False)
    assert not run.same_rows([[None]], [], False)
    assert run.same_rows([[1.005]], [["1.01"]], False)
    assert run.percentile(range(1, 21), .95) == 19


def test_basic_comparison_only_reads_allowed_synthetic_views(tmp_path):
    pytest.importorskip("sqlglot")
    from evals.compare import baseline_rows
    path = tmp_path / "synthetic.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("CREATE TABLE paid_items(quantity INTEGER); INSERT INTO paid_items VALUES(2);"
                         "CREATE VIEW v_paid_order_items AS SELECT quantity FROM paid_items;")
    assert baseline_rows(path, "SELECT SUM(quantity) FROM v_paid_order_items") == [(2,)]
    for query in ("SELECT SUM(quantity) FROM paid_items",
                  "SELECT quantity FROM v_paid_order_items",
                  "SELECT SUM(quantity) FROM v_paid_order_items; SELECT 1",
                  "SELECT SUM(quantity), random() FROM v_paid_order_items"):
        with pytest.raises((ValueError,sqlite3.DatabaseError)):
            baseline_rows(path,query)


def test_reference_drift_cannot_be_scored_as_a_match():
    with closing(sqlite3.connect(":memory:")) as db:
        case = {"reference_sql": "SELECT ? AS paid_orders", "params": [1], "limit": 1,
                "expected_columns": ["paid_orders"], "expected_rows": [[2]]}
        assert run.reference_matches(db, case, {}) == "reference drift"


def test_failures_count_toward_all_expected_denominators(monkeypatch, tmp_path):
    case = next(c for c in review.load_cases() if c.get("expected_chart") == "bar")
    def broken_provider(*args):
        raise RuntimeError("private diagnostic")
    monkeypatch.setattr(MockProvider, "generate_structured", broken_provider)
    result = run.run_split([case], {review.SNAPSHOT: tmp_path})
    for metric in ("route", "execution", "chart"):
        assert result[metric]["passed"] == 0 and result[metric]["total"] == 1
    assert result["trace"]["total"] == 0 and result["timing_count"] == 1
    assert result["failures"][0]["reasons"] == ["RuntimeError"]


def test_chart_units_and_axes_are_checked():
    case = {"expected_chart": "bar", "expected_columns": ["region", "units"], "expected_units": ["件"]}
    result = {"columns": [{}, {"unit": "件"}], "metrics": [{"id": "units", "unit": "件"}],
              "chart": {"type": "bar", "x": "region", "y": ["units"]}, "rows": [["华东", 20]]}
    assert run.chart_matches(result, case)
    result["chart"]["x"] = "channel"
    assert not run.chart_matches(result, case)
    result["chart"]["x"] = "region"
    result["metrics"][0]["unit"] = "CNY"
    assert not run.chart_matches(result, case)


def test_review_import_rejects_stale_or_duplicate_votes(tmp_path):
    cases = review.load_cases()
    sheet = tmp_path / "empty.csv"
    review.export(cases, sheet)
    assert review.summarize(cases, [sheet])["approved"] == 0
    with pytest.raises(FileExistsError):
        review.export(cases, sheet)

    def vote(reviewer, decision, **fields):
        path = tmp_path / (reviewer + ".csv")
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, review.HEADER)
            writer.writeheader()
            writer.writerow({**review.frozen(cases[0]), "reviewer": reviewer,
                             "decision": decision, **fields})
        return path

    one = vote("tester1", "approve")
    assert review.summarize(cases, [one])["approved"] == 1
    two = vote("tester2", "revise", notes="fixture")
    summary = review.summarize(cases, [one, two])
    assert summary["approved"] == 0
    assert summary["splits"]["dev"]["conflicts"] == [cases[0]["id"]]
    with pytest.raises(ValueError, match="Duplicate"):
        review.summarize(cases, [one, one])
    with pytest.raises(ValueError, match="modified"):
        review.summarize(cases, [vote("tester3", "approve", question="stale")])
    with pytest.raises(ValueError, match="notes"):
        review.summarize(cases, [vote("tester4", "revise")])


def test_html_is_offline_and_preserves_frozen_cells(tmp_path):
    cases = review.load_cases()
    cases[0]["question"] = '=1+1 </script><script>alert("bad")</script>'
    out = tmp_path / "review.html"
    review.export_html(cases, out)
    with pytest.raises(FileExistsError):
        review.export_html(cases, out)
    page = out.read_text(encoding="utf-8")
    assert 'default-src \'none\'' in page and "innerHTML" not in page
    assert page.count("</script>") == 2
    script = page.split("<script>", 1)[1].split("</script>", 1)[0]
    signature = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert f"script-src 'sha256-{signature}'" in page
    data = json.loads(page.split('id="dataset">')[1].split("</script>")[0])
    assert data["version"] == review.digest(cases)
    assert data["cases"] == cases and data["header"] == list(review.HEADER)
    assert data["cells"][0][review.HEADER.index("question")].startswith("'=")
    for row, case in zip(data["cells"], cases, strict=True):
        assert dict(zip(review.HEADER[:-3], row, strict=True)) == review.frozen(case)


def test_html_split_excludes_other_cases_and_has_distinct_version(tmp_path, monkeypatch):
    cases = review.load_cases()
    path = tmp_path / "nested" / "dev.html"
    monkeypatch.setattr(sys, "argv", ["review.py", "html", str(path), "--split", "dev"])
    review.main()
    page = path.read_text(encoding="utf-8")
    data = json.loads(page.split('id="dataset">')[1].split("</script>")[0])
    assert data["version"] != review.digest(cases)
    assert len(data["cases"]) == 60 and all(c["split"] == "dev" for c in data["cases"])
    assert all(review.digest(c) not in page for c in cases if c["split"] == "holdout")


@pytest.mark.parametrize("term", ["总计", "汇总结果", "合计吧"])
def test_total_followup_keeps_confirmed_filter(term):
    ask = MockProvider().generate_structured
    prior = ask("二月线上各品类订单数前两名").model_dump(mode="json")
    result = ask("不分组，只看" + term, prior)
    assert result.intent == "query" and result.metric_ids == ["paid_orders"]
    assert result.filters[0].value == "线上" and result.limit == 200
    assert not result.dimensions and not result.order_by
    assert ask("只看火星", prior).intent == "clarify"
    assert ask("只看总计", prior, "只看火星").intent == "clarify"


def test_monthly_granularity_after_clarification():
    ask = MockProvider().generate_structured
    question = "第二季度的客单价走势"
    pending = [{"question": question, "clarification": ask(question).clarification}]
    result = ask("每个月", pending=pending)
    assert result.intent == "query" and result.dimensions == ["month"]
    assert result.metric_ids == ["aov"] and result.date_range.start.month == 4
