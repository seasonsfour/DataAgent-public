import json
from datetime import date
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from app import llm
from app.models import Conversation, Membership, User, Session, Run, RunResult, Message, TraceSpan, write_session
from app.provider import MockProvider
from app.runs import process
from app.security import digest

ask = MockProvider().generate_structured


def plan(question, previous=None):
    p = ask(question, previous.model_dump(mode="json") if previous else None)
    assert p.intent == "query", p.clarification
    return p


@pytest.fixture
def analyst():
    # Keep multi-turn scenarios separate from the rate-limited demo accounts.
    with write_session() as s:
        user = User(email=f"{uuid4()}@test.invalid", password_hash="unused")
        s.add(user)
        s.flush()
        s.add(Membership(workspace_id="workspace-a", user_id=user.id, role="analyst"))
        s.commit()
        return user.id


def conversation(user):
    with write_session() as s:
        c = Conversation(workspace_id="workspace-a", dataset_id="dataset-a", user_id=user, title="test")
        s.add(c)
        s.commit()
        return c


def follow(c, question):
    with write_session() as s:
        r = Run(user_id=c.user_id, workspace_id=c.workspace_id, conversation_id=c.id,
                dataset_id=c.dataset_id, snapshot_id="demo-a-2026h1-v1", semantic_version=1,
                question=question, idempotency_key=str(uuid4()), input_hash=digest(question))
        s.add(r)
        s.flush()
        s.add(Message(run_id=r.id, conversation_id=r.conversation_id, role="user", content=question))
        s.commit()
    process(r.id)
    with Session() as s:
        return s.get(Run, r.id)


@pytest.mark.parametrize("q,start,end", [
    ("2026年第二季度", "2026-04-01", "2026-07-01"),
    ("2026Q1", "2026-01-01", "2026-04-01"),
    ("上季度", "2026-01-01", "2026-04-01"),
    ("2026 年 六月", "2026-06-01", "2026-07-01"),
    ("最近7天", "2026-06-24", "2026-07-01"),
    ("2026-05-31至2026-06-02", "2026-05-31", "2026-06-03"),
    ("2026年5月1日至5月6日", "2026-05-01", "2026-05-07"),
    ("2026年4月1日-4月15日", "2026-04-01", "2026-04-16"),
    ("6月1号到5号", "2026-06-01", "2026-06-06"),
    ("1月至6月", "2026-01-01", "2026-07-01"),
    ("上周", "2026-06-22", "2026-06-29"),
])
def test_periods(q, start, end):
    assert plan(q + "销售额").date_range.model_dump(mode="json") == {"start": start, "end_exclusive": end}


@pytest.mark.parametrize("q", ["2026年第三季度", "2025年上半年", "最近0天", "2月30日", "下半年"])
def test_bad_date_never_inherits(q):
    assert ask(q, plan("6月销售额").model_dump(mode="json")).intent == "unsupported"


def test_replacements_and_reset():
    original = plan("2026年第二季度华东地区各渠道销售额前2名")
    revised = plan("只看华南和华北", original)
    revised = plan("换成5月呢", revised)
    revised = plan("改成订单数", revised)
    assert revised.date_range.start == date(2026, 5, 1)
    assert revised.dimensions == ["channel"]
    assert revised.limit == 2 and revised.order_by[0].direction == "desc"
    assert revised.metric_ids == ["paid_orders"] and revised.order_by[0].field == "paid_orders"
    assert set(revised.filters[0].value) == {"华南", "华北"}
    filtered = plan("只看数码", revised)
    cleared = plan("不限地区", filtered)
    assert [f.value for f in cleared.filters] == ["数码"]
    assert plan("取消筛选", filtered).filters == []
    assert plan("按周看趋势", filtered).order_by == []
    assert plan("取消排名", revised).limit == 200
    new = plan("2026年4月退款额", revised)
    assert not (new.filters or new.order_by or new.dimensions)
    assert ask("重新开始，只看华东", revised.model_dump(mode="json")).intent == "clarify"


def test_top_and_multiple_metrics():
    assert plan("6月各销售渠道的销售额前两名").limit == 2
    assert plan("2026年上半年哪个月销售额最高").dimensions == ["month"]
    for q, direction in [("哪个渠道销售额最高", "desc"), ("哪个渠道销售额最低", "asc")]:
        p = plan("6月" + q)
        assert p.dimensions == ["channel"] and p.limit == 1 and p.order_by[0].direction == direction
    q = "6月各渠道销售额和订单数排名"
    assert "排名依据" in ask(q).clarification
    p = ask("按订单数排名", pending=q)
    assert p.metric_ids == ["paid_gmv", "paid_orders"] and p.order_by[0].field == "paid_orders"
    assert ask("6月退款额和销售额").intent == "unsupported"
    assert ask("6月各品类退款额").intent == "unsupported"


def test_changing_subject_and_ambiguous_inputs():
    prior = plan("6月各渠道销售额排名").model_dump(mode="json")
    assert ask("谢谢", prior).intent == "clarify"
    assert ask("只看华东", prior, "谢谢").filters[0].value == "华东"
    assert ask("6月销售额只看火星").intent == "clarify"
    assert ask("6月和5月销售额").intent == "clarify"
    assert ask("2026年5月订单数", prior, "6月销售额排名").dimensions == []


def test_explicit_causal_question_is_not_sent_to_model(deepseek_env, monkeypatch):
    monkeypatch.setattr(llm, "reserve", lambda *args: pytest.fail("unexpected model call"))
    result = llm.interpret_plan("id", 1, {"question": "为什么6月销售额下降了？", "previous": None, "pending": []})
    assert result.intent == "unsupported" and "无法判断原因" in result.clarification


def test_long_clarification_chain_requires_restatement():
    p = [{"question": "销售额", "clarification": "请补充日期"}] * 6
    ctx = {"question": "按渠道", "previous": None, "pending": p}
    assert llm.interpret_plan("id", 1, ctx).intent == "clarify"
    ctx["question"] = "重新开始，6月订单数"
    assert llm.interpret_plan("id", 1, ctx).metric_ids == ["paid_orders"]


@pytest.mark.parametrize("value", ["东北地区", "火星地区", "华东和西北", "淘宝渠道", "美妆品类"])
def test_unknown_condition_not_ignored(value):
    assert ask(f"2026年6月{value}销售额").intent == "clarify"


def test_continuous_clarification_and_persisted_context(analyst):
    c = conversation(analyst)
    rid = follow(c, "业绩最好的是谁？").id
    metric = follow(c, "销售额")
    period = follow(c, "2026年第二季度")
    done = follow(c, "渠道")
    assert metric.status == period.status == "NEEDS_CLARIFICATION"
    assert "排名维度" in period.message and "日期范围" not in period.message
    assert done.status == "SUCCEEDED"
    unclear = follow(c, "只看东北地区")
    assert unclear.status == "NEEDS_CLARIFICATION"
    corrected = follow(c, "华东")
    assert corrected.status == "SUCCEEDED"
    with Session() as s:
        for turn in (rid, metric.id, period.id, unclear.id):
            assert not s.get(RunResult, turn)
            assert "execute" not in s.scalars(select(TraceSpan.node).where(TraceSpan.run_id == turn)).all()
        result = s.get(RunResult, corrected.id).result_json
        assert result["date_range"]["start"] == "2026-04-01" and result["row_count"] == 1
        assert result["query"]["params"]["filter_0_0"] == "华东"
        assert "paid_gmv DESC" in result["query"]["sql"]
        assert corrected.message == result["summary"] and result["rows"][0][0] in corrected.message


@pytest.mark.parametrize("field,old", [("snapshot_id", "previous"), ("semantic_version", 2)])
def test_context_does_not_cross_scope(analyst, field, old):
    c = conversation(analyst)
    first = follow(c, "2026年6月销售额")
    assert first.status == "SUCCEEDED"
    assert follow(conversation(analyst), "只看华东").status == "NEEDS_CLARIFICATION"
    with write_session() as s:
        setattr(s.get(Run, first.id), field, old)
        s.commit()
    assert follow(c, "只看华东").status == "NEEDS_CLARIFICATION"


def test_provider_repairs_omitted_followup_fields(monkeypatch, deepseek_env):
    prior = plan("2026年第二季度各渠道销售额前2名").model_dump(mode="json")
    context = {"previous": prior, "pending": [{"question": "只看东北地区", "clarification": "请确认地区。"}],
               "question": "华东"}
    monkeypatch.setattr(llm, "reserve", lambda *a: ("id", 10))
    monkeypatch.setattr(llm, "settle", lambda *a: None)

    def respond(url, **kwargs):
        payload = json.loads(kwargs["json"]["messages"][1]["content"])
        assert payload["previous_confirmed_plan"] == prior
        assert payload["pending_clarifications"] == context["pending"]
        output = {"intent": "query", "metric_ids": ["paid_gmv"],
                  "date_range": {"start": "2026-01-01", "end_exclusive": "2026-07-01"}}
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"choices": [{"message": {"content": json.dumps(output)}}]})

    monkeypatch.setattr(llm.httpx, "post", respond)
    p = llm.interpret_plan("id", 1, context)
    assert p.date_range.start == date(2026, 4, 1)
    assert p.filters[0].value == "华东"
    assert p.dimensions == ["channel"] and p.order_by[0].direction == "desc" and p.limit == 2
