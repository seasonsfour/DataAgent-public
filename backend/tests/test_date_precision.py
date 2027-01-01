"""Date expressions must preserve the scope of each business question."""
from datetime import date

import pytest

from app.analytics import compile_plan, execute
from app.periods import AmbiguousDate, has_day_qualifier, parse_dates
from app.provider import resolve_plan
from app.semantic import bounds, dataset_dates


@pytest.mark.parametrize("text,start,end", [
    ("六月一日", "2026-06-01", "2026-06-02"),
    ("六月二十一号", "2026-06-21", "2026-06-22"),
    ("六月份的十五号", "2026-06-15", "2026-06-16"),
    ("2026 年 六月 十一日 至 二十日", "2026-06-11", "2026-06-21"),
    ("五月三十一号到六月二日", "2026-05-31", "2026-06-03"),
    ("六月一到七号", "2026-06-01", "2026-06-08"),
    ("六月一到七", "2026-06-01", "2026-06-08"),
    ("2026年6月1", "2026-06-01", "2026-06-02"),
    ("6月1-7", "2026-06-01", "2026-06-08"),
    ("6月前7天", "2026-06-01", "2026-06-08"),
    ("六月的前七日", "2026-06-01", "2026-06-08"),
    ("本月的前七天", "2026-06-01", "2026-06-08"),
    ("上个月最后一天", "2026-05-31", "2026-06-01"),
    ("6月份最后两天", "2026-06-29", "2026-07-01"),
    ("6月第三天", "2026-06-03", "2026-06-04"),
    ("六月上旬", "2026-06-01", "2026-06-11"),
    ("六月中旬", "2026-06-11", "2026-06-21"),
    ("二月下旬", "2026-02-21", "2026-03-01"),
])
def test_specific_day_or_interval(text, start, end):
    assert has_day_qualifier(text)
    plan = resolve_plan(text + "销售额")
    assert plan.intent == "query" and not plan.order_by
    assert compile_plan(plan, "demo_a", True).params == {"start_date": start, "end_date": end}


def test_written_dates_query_the_same_rows():
    def result(question):
        plan = resolve_plan(question)
        candidate = compile_plan(plan, "demo_a", True)
        return execute(candidate, plan, "demo_a")[0]

    assert result("六月一日销售额") == result("6月1日销售额") != result("六月销售额")
    assert result("六月前七天销量") == result("6月1日至7日销量") != result("六月销量")


@pytest.mark.parametrize("text", [
    "六月初", "六月底", "六月上半月", "六月第一周", "6月周末", "六月最近7天",
    "六月一日和七日", "2026年6月1日和6月5日", "6月前7天和最后3天", "6月1日以来",
    "截至六月五日", "上周一", "本月上半月", "6月第二个星期", "六月一日后",
    "昨天和今天", "上周与本周", "五月和上月", "最近七天和最近三天",
])
def test_unresolved_modifier_never_defaults_to_whole_month_or_previous_period(text):
    with pytest.raises(AmbiguousDate):
        parse_dates(text)
    prior = resolve_plan("五月华东销售额").model_dump(mode="json")
    assert resolve_plan("改成" + text, prior).intent == "clarify"


@pytest.mark.parametrize("text", ["二月二十九号", "六月三十一日", "6月前0天", "六月前31天", "六月七日至一日"])
def test_invalid_dates_do_not_inherit(text):
    prior = resolve_plan("五月销量").model_dump(mode="json")
    assert resolve_plan("改成" + text, prior).intent == "unsupported"


def test_explicit_days_keep_context_but_do_not_override_grain_or_ranking():
    prior = resolve_plan("五月华东各渠道销售额前两名").model_dump(mode="json")
    plan = resolve_plan("改成六月前七天", prior)
    assert plan.date_range.end_exclusive == date(2026, 6, 8)
    assert plan.filters[0].value == "华东" and plan.dimensions == ["channel"]
    assert plan.limit == 2 and plan.order_by[0].direction == "desc"
    tail = resolve_plan("六月最后七天各渠道销量前两名")
    assert tail.limit == 2 and tail.order_by[0].direction == "desc"
    daily = resolve_plan("六月前七天按日看销量趋势")
    assert daily.dimensions == ["day"] and daily.date_range.end_exclusive == date(2026, 6, 8)
    assert not has_day_qualifier("六月每周销售额")
    assert resolve_plan("六月每周销售额").dimensions == ["week"]
    assert parse_dates("2026-06") == parse_dates("六月")


@pytest.mark.parametrize("question,period,grain", [
    ("上个月哪一天的客单价最大？", "上个月", "day"),
    ("上半年哪一天卖出最多的销售件数？", "上半年", "day"),
    ("六月哪一周销售额最高", "六月", "week"),
])
def test_time_ranking_preserves_requested_period(question, period, grain):
    assert not has_day_qualifier(question)
    plan = resolve_plan(question)
    assert plan.dimensions == [grain] and plan.limit == 1
    assert plan.date_range.model_dump() == parse_dates(period)


@pytest.mark.parametrize("group", ["每一天", "每一周", "每一日", "每一个星期"])
def test_grouping_is_not_a_single_date(group):
    assert not has_day_qualifier(group)
    assert parse_dates("六月" + group + "的销量") == parse_dates("六月")
    assert parse_dates("6月前7天" + group + "的销量") == parse_dates("6月前7天")
    assert resolve_plan("六月" + group + "的销量").dimensions == [
        "week" if "周" in group or "星期" in group else "day"]


def test_cross_year_leap_day_and_partial_snapshot():
    token = bounds.set(dataset_dates("2023-12-29", "2024-03-05"))
    try:
        assert parse_dates("2023-12-31至2024-01-01") == {
            "start": date(2023, 12, 31), "end_exclusive": date(2024, 1, 2)}
        assert parse_dates("二月最后一天") == parse_dates("二月二十九日")
        assert parse_dates("三月前五天")["end_exclusive"] == date(2024, 3, 6)
        assert resolve_plan("三月前七天销量").intent == "unsupported"
    finally:
        bounds.reset(token)


def test_relative_days_in_previous_calendar_year():
    token = bounds.set(dataset_dates("2026-12-01", "2027-01-04"))
    try:
        assert parse_dates("上个月前七天") == {
            "start": date(2026, 12, 1), "end_exclusive": date(2026, 12, 8)}
        assert resolve_plan("本月前7天销量").intent == "unsupported"
    finally:
        bounds.reset(token)
