"""Scope must survive the whole conversation, including optional model review."""
import json

import pytest
from sqlalchemy import select

from app import llm
from app.models import RunResult, Session, TraceSpan
from app.provider import resolve_plan
from app.semantic import SPEC
from test_dialogue import analyst, conversation, follow


def review(question, response, *, previous=None, pending=None):
    context = dict(question=question, previous=previous, pending=pending or [], spec=SPEC)
    requests = []

    def answer(payload, ceiling):
        requests.append(json.loads(payload["messages"][1]["content"]))
        return response.model_dump_json()

    plan = llm.interpret_plan(None, None, context, benchmark_request=answer)
    return plan, context, requests


@pytest.mark.parametrize("text", [
    "六月线下销售额", "六月线上和线下销售额", "六月华东和大理销售额",
    "六月销售额只看门店和直播间", "六月销售额只看火星和华东",
    "六月销售额，渠道是直播间", "六月销售额只看华东和北极地区",
    "六月华东、华北和大理销售额", "六月华东和大理各渠道销售额",
])
def test_unknown_filters_stop_before_model(deepseek_env, text):
    plan, _, requests = review(text, resolve_plan("6月销售额"))
    assert plan.intent == "clarify" and not requests


def test_offline_follow_up_keeps_other_constraints(analyst):
    c = conversation(analyst)
    first = follow(c, "六月华东线下销售额")
    assert first.status == "NEEDS_CLARIFICATION"
    assert "门店" in first.message and "经销" in first.message
    with Session() as s:
        assert s.get(RunResult, first.id) is None
        assert "execute" not in s.scalars(select(TraceSpan.node).filter_by(run_id=first.id)).all()
    for reply, values in [("门店和经销", ["门店", "经销"]), ("不限渠道", None)]:
        run = follow(c, reply)
        assert run.status == "SUCCEEDED"
        with Session() as s:
            result = s.get(RunResult, run.id).result_json
        assert result["date_range"]["start"] == "2026-06-01"
        assert result["metrics"][0]["id"] == "paid_gmv"
        expected = {"region": "华东"}
        if values:
            expected["channel"] = values
        assert {f["field"]: f["value"] for f in result["filters"]} == expected


def test_short_reply_can_only_resolve_the_specific_channel_prompt():
    assert resolve_plan("两者都要", pending="六月线下销售额") == resolve_plan("六月门店和经销销售额")
    assert resolve_plan("两者都要", pending="六月未知渠道销售额").intent == "clarify"
    assert resolve_plan("两者都要", pending="六月线上和线下销售额").intent == "clarify"


def test_no_partial_multi_metric_query(deepseek_env):
    for text in ("六月销售额和出货量", "六月出货量和收了多少钱"):
        plan, _, requests = review(text, resolve_plan("六月销量"))
        assert plan.intent == "clarify" and not requests
        assert resolve_plan("销售额和销售件数", pending=text) == resolve_plan("六月销售额和销售件数")


def test_new_question_with_candidate_metric_drops_old_filters(deepseek_env):
    previous = resolve_plan("五月华南各渠道销售额前两名").model_dump(mode="json")
    expected = resolve_plan("六月销量")
    plan, _, requests = review("六月出货量", expected, previous=previous)
    assert plan == expected and requests[0]["previous_confirmed_plan"] is None


def test_model_cannot_change_units_or_invent_refund_counts(deepseek_env):
    plan, _, _ = review("六月订单支付了多少元", resolve_plan("六月订单数"))
    assert plan.intent == "clarify"
    plan, _, requests = review("六月退还了多少笔", resolve_plan("六月订单数"))
    assert plan.intent == "unsupported" and not requests


def test_filter_equivalence_and_negation_are_per_dimension(deepseek_env):
    target = resolve_plan("六月华南和华东销售额")
    equivalent = target.model_copy(deep=True)
    equivalent.filters[0].value.reverse()
    assert review("六月华南和华东销售额", equivalent)[0] == target
    plan, _, _ = review("六月门店销售额不看华东", resolve_plan("六月线上销售额"))
    assert plan.intent == "clarify" and "渠道" in plan.clarification


@pytest.mark.parametrize("text, expected", [
    ("六月华东成交了多少张订单", "六月华东订单数"),
    ("六月各渠道一共收了多少钱", "六月各渠道销售额"),
    ("六月华东出货量", "六月华东销量"),
    ("六月平均一单花费多少", "六月客单价"),
    ("六月给买家退回了几元", "六月退款额"),
])
def test_model_can_complete_supported_retail_phrases(deepseek_env, text, expected):
    assert resolve_plan(text).intent == "clarify"
    target = resolve_plan(expected)
    plan, context, requests = review(text, target)
    assert plan == target and len(requests) == 1
    assert target.metric_ids[0] in requests[0]["candidate_metric_ids"]
    assert "指标" in context["corrections"][0]


def test_unresolved_metric_keeps_explicit_scope(deepseek_env):
    text = "六月华东成交了多少张订单"
    plan, _, requests = review(text, resolve_plan("六月订单数"))
    assert len(requests) == 1
    assert plan == resolve_plan("六月华东订单数")
    for bad in ("六月华东销售额", "五月华东订单数", "六月华东门店订单数",
                "六月华东销售额和订单数", "六月华东各地区订单数前两名"):
        plan, _, _ = review(text, resolve_plan(bad))
        assert plan.intent == "clarify" and not plan.metric_ids


@pytest.mark.parametrize("text", [
    "六月华东", "六月业绩", "六月哪个地区最好", "各渠道收了多少钱",
    "六月线下收了多少钱", "六月收了多少钱趋势", "六月收了多少钱，为什么下降",
])
def test_incomplete_request_never_sent_for_guessing(deepseek_env, text):
    plan, _, requests = review(text, resolve_plan("六月华东销售额"))
    assert plan.intent != "query" and not requests


@pytest.mark.parametrize("other, label", [
    ("6月销售额", "日期"), ("6月1日订单数", "指标"),
    ("6月1日门店销售额", "渠道"), ("6月1日华南销售额", "地区"),
])
def test_disagreement_requires_clarification(deepseek_env, other, label):
    plan, _, requests = review("六月一日华东销售额", resolve_plan(other))
    assert len(requests) == 1 and plan.intent == "clarify"
    assert label in plan.clarification


def test_explicit_dimensions_and_unsupported_model_decisions(deepseek_env):
    expected = resolve_plan("六月华东各渠道销售额")
    plan, _, _ = review("六月华东销售额，把渠道拆开看", expected)
    assert plan == expected
    for response in (resolve_plan("销售额"), resolve_plan("利润")):
        plan, _, requests = review("六月华东成交了多少张订单", response)
        assert len(requests) == 1 and plan == response


def test_no_sql_on_conflict_and_followup_can_resolve_it(analyst, deepseek_env, monkeypatch):
    c = conversation(analyst)
    replies = iter(["6月销售额", "6月1日销售额"])
    monkeypatch.setattr(llm, "model_request", lambda *_: (resolve_plan(next(replies)).model_dump_json(), {}))
    first = follow(c, "六月一日销售额")
    assert first.status == "NEEDS_CLARIFICATION"
    assert "2026-06-01" in first.message and "2026-06-30" in first.message
    done = follow(c, "就查6月1日")
    assert done.status == "SUCCEEDED"
    with Session() as s:
        assert s.get(RunResult, first.id) is None
        assert "execute" not in s.scalars(select(TraceSpan.node).filter_by(run_id=first.id)).all()
        assert s.get(RunResult, done.id).result_json["rows"] == [["850174.84"]]


def test_candidate_metric_is_checked_and_persisted(analyst, deepseek_env, monkeypatch):
    c = conversation(analyst)
    monkeypatch.setattr(llm, "model_request", lambda *_: (resolve_plan("六月华东销量").model_dump_json(), {}))
    run = follow(c, "六月华东出货量")
    assert run.status == "SUCCEEDED"
    with Session() as s:
        actual = s.get(RunResult, run.id).result_json
        assert "SUM(quantity)" in actual["query"]["sql"]
        assert actual["query"]["params"]["filter_0_0"] == "华东"
        assert "销售件数" in actual["corrections"][0]
