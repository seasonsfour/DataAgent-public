from decimal import Decimal

from app.analytics import compile_plan, execute, result_envelope
from app.provider import MockProvider
from app.semantic import Filter


def result(question, rows):
    plan = MockProvider().generate_structured(question)
    return result_envelope("run", plan, compile_plan(plan, "demo_a", True), rows, 8, "demo", 1)


def test_money_and_units_are_based_on_displayed_values():
    r = result("6月华东销售额和订单数", [(Decimal("1234.565"), 82)])
    assert r["rows"] == [["1234.57", 82]]
    assert "1,234.57 元" in r["summary"] and "82 单" in r["summary"]
    assert "2026-06-01 至 2026-06-30" in r["scope"] and "华东" in r["scope"]


def test_empty_unmatched_count_differs_from_zero_and_null():
    plan = MockProvider().generate_structured("6月订单数")
    plan.filters = [Filter(field="channel", op="eq", value="无匹配渠道")]
    candidate = compile_plan(plan, "demo_a", True)
    rows, ms = execute(candidate, plan, "demo_a")
    r = result_envelope("run", plan, candidate, rows, ms, "demo", 1)
    assert r["rows"] == [] and r["row_count"] == 0
    assert "调整筛选" in r["summary"] and "无匹配渠道" in r["scope"]
    assert "0 单" in result("6月订单数", [(0,)])["summary"]
    assert "0.00 元" in result("6月销售额", [(0,)])["summary"]
    assert "暂无数据" in result("6月客单价", [(None,)])["summary"]


def test_ranking_shares_only_for_complete_additive_results():
    rows = [("线上", 60), ("门店", 20), ("经销", 20)]
    r = result("6月各渠道销售额排名", rows)
    assert "线上" in r["summary"] and "60.0%" in r["summary"] and "并列最低" in r["summary"]
    assert "从高到低" in r["scope"]
    limited = result("6月各渠道销售额前2名", rows)
    assert limited["truncated"] and limited["row_count"] == 2
    assert "截断" in limited["summary"] and "经销" not in limited["summary"] and "%" not in limited["summary"]
    assert "最低" not in limited["summary"] and "前 2 项" in limited["summary"]
    assert "线上渠道的已支付订单销售额最高" in result("6月哪个渠道销售额最高", rows)["summary"]
    assert "%" not in result("6月各渠道客单价", rows)["summary"]
    orders = result("6月各品类订单数", [("数码", 10), ("家居", 5)])["summary"]
    assert "%" not in orders and "不可直接相加" in orders
    missing = result("6月各渠道销售额", rows + [("未知", None)])["summary"]
    assert "缺少" in missing and "%" not in missing
    assert "各占" in result("6月各渠道销售额", [("A", 3), ("B", 3), ("C", 1)])["summary"]


def test_trend_uses_time_order_and_skips_nulls_and_zero_denominators():
    summary = result("6月每日销售额", [("2026-06-03", 15), ("2026-06-02", None), ("2026-06-01", 10)])["summary"]
    assert "增加 5.00 元" in summary and "50.0%" in summary and "未计入比较" in summary
    zero = result("6月每日订单数", [("2026-06-01", 0), ("2026-06-02", 2)])["summary"]
    assert "增加 2 单" in zero and "%" not in zero
    partial = result("4月每周销售额", [("2026-03-30", 200), ("2026-04-27", 120)])["summary"]
    assert "2026-04-01" in partial and "2026-03-30" not in partial
    assert "减少 80.00 元" in partial and "不完整时段" in partial
