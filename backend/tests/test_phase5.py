import json
import pytest

from app import llm
from app.provider import resolve_plan
from app.analytics import compile_plan, execute


def ask(q, prior=None):
    return resolve_plan(q, prior.model_dump(mode="json") if prior else None)


def test_negative_region_compiles_to_safe_complement():
    p = ask("2026年6月不看华东地区的销售额")
    assert p.filters[0].value == ["华北", "华南", "西南"]
    candidate = compile_plan(p, "demo_a", True)
    actual = execute(candidate, p, "demo_a")[0][0][0]
    all_regions = ask("2026年6月各地区销售额")
    rows, _ = execute(compile_plan(all_regions,"demo_a",True), all_regions,"demo_a")
    assert actual == pytest.approx(sum(v for region,v in rows if region != "华东"), abs=.01)
    assert ask("排除华南和华北", p).filters[0].value == "西南"
    assert ask("不看华北", ask("6月华北订单数")).intent != "query"


@pytest.mark.parametrize("q", ["江苏销售额", "华东和江苏的销售额", "不看江苏销售额", "华北或门店销售额",
                               "销售额大于1000的地区", "各品类销量前201名", "排除线上和华东销售额"])
def test_do_not_broaden_unsupported_conditions(q):
    assert ask("2026年6月"+q).intent != "query"


def test_combined_filter_and_group():
    p = ask("2026年6月华东和华北销售额分别是多少")
    assert p.dimensions == ["region"] and p.filters[0].value == ["华东","华北"]
    assert not ask("2026年6月华东和华北销售额合计").dimensions
    p = ask("按地区和渠道统计销售额",p)
    assert set(p.dimensions)=={"channel","region"}
    assert len(p.filters)==1


@pytest.mark.parametrize("q,field,direction,n", [
    ("各地区销售额倒数两名","region","asc",2),
    ("各渠道订单数后两名","channel","asc",2),
    ("销量最好的两个品类","category","desc",2),
    ("销量最低的三个品类","category","asc",3),
    ("各品类订单数前十二名","category","desc",12),
])
def test_rank_and_followup(q,field,direction,n):
    p = ask("2026年6月"+q)
    assert p.dimensions == [field] and p.limit==n and p.order_by[0].direction==direction
    revised = ask("改成降序",p)
    assert revised.limit==n and revised.order_by[0].direction=="desc"
    assert ask("换成五月呢",revised).date_range.start.month == 5


def test_ambiguous_filters_stay_local(deepseek_env):
    def fail(*_):
        pytest.fail("unexpected provider call")
    ctx = dict(question="6月江苏销售额", previous=None, pending=[])
    assert llm.interpret_plan(None,None,ctx,benchmark_request=fail).intent=="clarify"


def test_negative_condition_beats_provider_guess(deepseek_env):
    def respond(payload, cap):
        fields=json.loads(payload["messages"][1]["content"])["parsed_fields"]
        assert fields["filters"][0]["value"]==["华北","华南","西南"]
        return ask("6月华东销售额").model_dump_json()
    ctx=dict(question="6月不看华东销售额",previous=None,pending=[])
    plan=llm.interpret_plan(None,None,ctx,benchmark_request=respond)
    assert plan.filters[0].value==["华北","华南","西南"]
