from collections import Counter
from decimal import Decimal
from app.analytics import compile_plan,execute,result_envelope
from app.provider import resolve_plan


def result(text):
    p=resolve_plan(text)
    sql=compile_plan(p,"demo_a",True)
    rows,ms=execute(sql,p,"demo_a")
    return result_envelope("test",p,sql,rows,ms,"demo",1)


def test_rank_slice_and_per_group():
    r=result("6月每个地区销量最高的两个品类")
    assert Counter(row[0] for row in r["rows"])=={"华东":2,"华南":2,"华北":2,"西南":2}
    for region in {row[0] for row in r["rows"]}:
        assert [row[1:] for row in r["rows"] if row[0]==region]==result(f"6月{region}各品类销量前两名")["rows"]
    second=result("6月各渠道销售额第二名")
    assert second["rows"]==result("6月各渠道销售额排名")["rows"][1:2]
    assert "第 2 名" in second["summary"] and "最高" not in second["summary"]


def test_comparisons():
    r=result("6月华东和华北的销售额差多少")
    a,b=[Decimal(row[1]) for row in r["rows"]]
    assert f"{abs(a-b):,}" in r["summary"]
    assert result("6月各渠道销售额占比")["summary"].count("%")==3
    assert resolve_plan("6月各品类订单数占比").intent!="query"


def test_date_filter_and_unsupported():
    assert result("2026年前三个月的销售额")["rows"]==result("2026年第一季度销售额")["rows"]
    assert result("6月不统计华东的销售额")["rows"]==result("6月华北华南西南的销售额")["rows"]
    assert resolve_plan("6月宁波的销售额").intent=="clarify"
    assert resolve_plan("6月各渠道销售额中位数").intent=="unsupported"
