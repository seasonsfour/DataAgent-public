from dataclasses import replace
from decimal import Decimal
import sqlite3
import pytest
from app.provider import MockProvider
from app.semantic import QueryPlan
from app.analytics import compile_plan,guard,execute,result_envelope,PolicyError,local_path

def test_dates_and_followup():
    p=MockProvider()
    plan=p.generate_structured("最近7天订单数")
    assert plan.date_range.start.isoformat()=="2026-06-24"
    assert plan.date_range.end_exclusive.isoformat()=="2026-07-01"
    follow=p.generate_structured("只看华东地区",plan.model_dump(mode="json"))
    assert follow.metric_ids==["paid_orders"] and follow.filters[0].value=="华东"
    assert p.generate_structured("2026年12月销售额").intent=="unsupported"
    assert p.generate_structured("销售额").intent=="clarify"
    assert p.generate_structured("2026年6月",pending="销售额").intent=="query"
    assert p.generate_structured("2026年6月销售额和退款额").intent=="unsupported"
    assert p.generate_structured("2026年1月至6月销售额").date_range.start.isoformat()=="2026-01-01"
    assert p.generate_structured("2026年1月至6月销售额").date_range.end_exclusive.isoformat()=="2026-07-01"
    assert p.generate_structured("只看未知地区",plan.model_dump(mode="json")).intent=="clarify"

@pytest.mark.parametrize("sql",[
 "SELECT * FROM users","SELECT * FROM demo_b.v_paid_order_items","SELECT pg_sleep(10)",
 "SELECT 1; DROP TABLE orders","UPDATE orders SET status='paid'","SELECT * FROM pg_catalog.pg_user",
 "WITH x AS (SELECT 1) SELECT * FROM x","SELECT 1 UNION SELECT 2","SELECT (SELECT 1)",
 "SELECT order_id FROM v_paid_order_items","SELECT * INTO test FROM v_paid_order_items",
 "SELECT * FROM v_paid_order_items JOIN refunds ON 1=1"])
def test_guard_rejects_changed_sql(sql):
    plan=MockProvider().generate_structured("2026年6月销售额")
    c=compile_plan(plan,"demo_a",True)
    guard(c,plan,"demo_a",True)
    with pytest.raises(PolicyError): guard(replace(c,sql=sql),plan,"demo_a",True)

def test_bound_value_is_not_sql():
    plan=QueryPlan(intent="query",metric_ids=["paid_gmv"],dimensions=["channel"],date_range={"start":"2026-06-01","end_exclusive":"2026-07-01"},filters=[{"field":"region","op":"eq","value":"华东' OR 1=1 --"}])
    c=compile_plan(plan,"demo_a",True)
    assert "OR 1=1" not in c.sql
    assert c.params["filter_0_0"]=="华东' OR 1=1 --"
    assert execute(c,plan,"demo_a")[0]==[]

def test_actual_reference():
    p=MockProvider().generate_structured("2026年6月各渠道销售额排名")
    c=compile_plan(p,"demo_a",True)
    actual,ms=execute(c,p,"demo_a")
    with sqlite3.connect(local_path("demo_a")) as db:
        expected=db.execute("SELECT channel,SUM(line_amount) FROM paid_items WHERE business_date LIKE '2026-06-%' GROUP BY channel ORDER BY SUM(line_amount) DESC,channel").fetchall()
    assert [(a,round(b,2)) for a,b in actual]==[(a,round(b,2)) for a,b in expected]
    r=result_envelope("test",p,c,actual,ms,"v1",1)
    assert r["chart"]["type"]=="bar" and r["row_count"]==3
    assert isinstance(r["rows"][0][1],str)

