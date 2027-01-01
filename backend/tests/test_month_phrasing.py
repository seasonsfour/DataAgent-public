"""A monthly comparison must keep both periods and the shared query scope."""
from datetime import date

import pytest
from sqlalchemy import select

from app.language import prepare
from app.models import RunResult, Session, TraceSpan
from app.planning import validate_task
from app.provider import resolve_plan
from app.semantic import bounds, dataset_dates
from test_dialogue import analyst, conversation, follow


def plan(text, previous=None):
    ctx = dict(question=text, previous=previous, pending=[])
    decision = prepare(ctx)
    task = ctx.get("analysis")
    return decision or validate_task(resolve_plan(ctx["question"], previous), task), task


@pytest.mark.parametrize("text", [
    "和上个月比", "跟上月比一下呢", "与上月相比", "同上个月比较", "对比一下上月",
    "较上月增长了多少", "比前一个月下降多少", "和四月比", "与4月的差额", "上个月对比", "对比四月",
])
def test_month_followup_anchors_to_the_confirmed_month(text):
    prior = resolve_plan("五月华东各渠道销售额")
    result, task = plan(text, prior.model_dump(mode="json"))
    assert result == prior
    assert task == {"mode": "compare", "main": prior.date_range.model_dump(),
                    "baseline": {"start": date(2026, 4, 1), "end_exclusive": date(2026, 5, 1)}}


@pytest.mark.parametrize("text,main,base", [
    ("六月华东销售额和上个月比", 6, 5),
    ("这个月华东销售额相比上月变化多少", 6, 5),
    ("上月和本月华东销售额对比", 6, 5),
    ("今年六月份华东销售额比上个月增长多少", 6, 5),
    ("五月华东销售额比六月多多少", 5, 6),
    ("五月和六月华东销售额差多少", 6, 5),
    ("六月vs五月华东销售额", 6, 5),
])
def test_comparison_direction_and_shared_filter(text, main, base):
    result, task = plan(text)
    assert result == resolve_plan(f"{main}月华东销售额")
    assert task["main"]["start"] == date(2026, main, 1)
    assert task["baseline"]["start"] == date(2026, base, 1)


@pytest.mark.parametrize("text", [
    "六月一日销售额和上个月比", "六月一日至七日和上月比", "和五月三号比",
    "对比五月和六月上旬销售额", "五月与六月前七天销售额差多少", "六月底销售额比五月多多少",
    "六月第一周与上月比", "对比五月和六月一号", "六月上半月和上个月比",
    "和前两个月比", "对比上上个月", "六月和上月", "五月华东和六月华北销售额对比",
    "六月华东销售额和上个月华北比", "和上个月比，往前推一个月",
])
def test_ambiguous_or_partial_comparisons_never_become_whole_months(text):
    prior = resolve_plan("六月华东销售额").model_dump(mode="json")
    result, task = plan(text, prior)
    assert result.intent == "clarify" and task is None


def test_standalone_and_partial_months():
    prior = resolve_plan("五月华东销售额").model_dump(mode="json")
    result, task = plan("上个月", prior)
    assert result.date_range.start == date(2026, 5, 1) and task is None
    partial = resolve_plan("六月一号华东销售额").model_dump(mode="json")
    for context in (partial, None):
        assert plan("和上个月比", context)[0].intent == "clarify"
    token = bounds.set(dataset_dates("2026-04-01", "2026-06-15"))
    try:
        assert plan("本月销售额和上月比")[0].intent == "clarify"
    finally:
        bounds.reset(token)


def test_monthly_comparison_uses_both_filtered_queries(analyst):
    chat = conversation(analyst)
    assert follow(chat, "六月华东销售额").status == "SUCCEEDED"
    job = follow(chat, "和上个月比，只看门店")
    assert job.status == "SUCCEEDED"
    with Session() as s:
        result = s.get(RunResult, job.id).result_json
    base, = result["analysis"]["steps"]
    assert result["date_range"]["start"] == "2026-06-01"
    assert base["date_range"]["start"] == "2026-05-01"
    assert base["filters"] == result["filters"]
    assert {f["field"]: f["value"] for f in result["filters"]} == {"region": "华东", "channel": "门店"}
    unclear = follow(chat, "和五月一号比")
    assert unclear.status == "NEEDS_CLARIFICATION"
    with Session() as s:
        assert s.get(RunResult, unclear.id) is None
        assert "execute" not in s.scalars(select(TraceSpan.node).filter_by(run_id=unclear.id)).all()


def test_correcting_a_filter_keeps_both_months(analyst):
    chat = conversation(analyst)
    first = follow(chat, "对比五月和六月线下销售额")
    assert first.status == "NEEDS_CLARIFICATION"
    job = follow(chat, "门店")
    assert job.status == "SUCCEEDED"
    with Session() as s:
        result = s.get(RunResult, job.id).result_json
    base, = result["analysis"]["steps"]
    assert result["date_range"]["start"] == "2026-06-01"
    assert base["date_range"]["start"] == "2026-05-01"
    assert base["filters"] == result["filters"] == [{"field": "channel", "op": "eq", "value": "门店"}]


def test_month_reply_and_reset_after_a_clarification(analyst):
    chat = conversation(analyst)
    assert follow(chat, "和上个月比").status == "NEEDS_CLARIFICATION"
    job = follow(chat, "五月华东销售额")
    assert job.status == "SUCCEEDED"
    with Session() as s:
        result = s.get(RunResult, job.id).result_json
    base, = result["analysis"]["steps"]
    assert result["date_range"]["start"] == "2026-05-01"
    assert base["date_range"]["start"] == "2026-04-01"
    assert base["filters"][0]["value"] == "华东"
    assert follow(chat, "和上个月比，只看线下").status == "NEEDS_CLARIFICATION"
    reset = follow(chat, "重新开始，三月销量")
    assert reset.status == "SUCCEEDED"
    with Session() as s:
        single = s.get(RunResult, reset.id).result_json
    assert single["date_range"]["start"] == "2026-03-01"
    assert "analysis" not in single and not single["filters"]


def test_supplied_month_and_metric_in_separate_turns(analyst):
    chat = conversation(analyst)
    for question in ("和上个月比", "五月华东"):
        assert follow(chat, question).status == "NEEDS_CLARIFICATION"
    job = follow(chat, "销售额")
    assert job.status == "SUCCEEDED"
    with Session() as s:
        result = s.get(RunResult, job.id).result_json
    base, = result["analysis"]["steps"]
    assert base["date_range"]["start"] == "2026-04-01"
    assert base["filters"][0]["value"] == "华东"


def test_partial_period_can_be_corrected_to_a_full_month(analyst):
    chat = conversation(analyst)
    assert follow(chat, "六月一日华东销售额").status == "SUCCEEDED"
    assert follow(chat, "和上个月比").status == "NEEDS_CLARIFICATION"
    job = follow(chat, "改成六月")
    assert job.status == "SUCCEEDED"
    with Session() as s:
        result = s.get(RunResult, job.id).result_json
    assert result["date_range"]["end_exclusive"] == "2026-07-01"
    assert result["analysis"]["steps"][0]["date_range"]["start"] == "2026-05-01"
    assert result["filters"][0]["value"] == "华东"
