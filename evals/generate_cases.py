"""Deterministically generate starter regression cases; not human-reviewed holdout data."""
import json
from pathlib import Path
from datetime import date,timedelta
ROOT=Path(__file__).parent
metrics={"销售额":("paid_gmv","SUM(line_amount)","paid_items"),"订单数":("paid_orders","COUNT(DISTINCT order_id)","paid_items"),"销售件数":("units","SUM(quantity)","paid_items"),"客单价":("aov","1.0*SUM(line_amount)/NULLIF(COUNT(DISTINCT order_id),0)","paid_items"),"退款额":("refund_amount","SUM(refund_amount)","refunds")}
cases=[]
def add(question,route,sql=None,params=None,context=None,pending=None):
    index=len(cases)
    cases.append({"id":f"business-{index+1:03}","split":"dev" if index%2==0 else "holdout","question":question,"workspace":"workspace-a","dataset":"dataset-a","snapshot":"demo-a-2026h1-v1","semantic_version":1,"context":context,"pending":pending,"expected_route":route,"reference_sql":sql,"params":params or []})
for label,(mid,expr,table) in metrics.items():
    for month in range(1,7):
        a=date(2026,month,1);b=date(2026,month+1,1)
        params=[str(a),str(b)]
        add(f"2026年{month}月{label}","query",f"SELECT {expr} FROM {table} WHERE business_date>=? AND business_date<?",params)
        add(f"2026年{month}月各渠道{label}排名","query",f"SELECT channel,{expr} FROM {table} WHERE business_date>=? AND business_date<? GROUP BY channel ORDER BY {expr} DESC,channel ASC",params)
        add(f"2026年{month}月华东地区{label}","query",f"SELECT {expr} FROM {table} WHERE business_date>=? AND business_date<? AND region='华东'",params)
for label,(mid,expr,table) in metrics.items():
    for month in (3,6):
        a=date(2026,month,1);b=date(2026,month+1,1)
        context={"intent":"query","metric_ids":[mid],"dimensions":[],"date_range":{"start":str(a),"end_exclusive":str(b)},"filters":[],"order_by":[],"limit":200,"clarification":None}
        add("只看华北地区","query",f"SELECT {expr} FROM {table} WHERE business_date>=? AND business_date<? AND region='华北'",[str(a),str(b)],context)
for q in ["销售额","订单数","销售件数","客单价","退款额","2026年6月表现怎么样","各渠道表现","业务最好的是谁","2026年6月销售额趋势","2026年6月销售额排名"]:
    add(q,"clarify")
for q in ["2026年12月销售额","2025年3月订单数","2026年7月销量","2026年6月退款率","2026年6月净销售额","2026年6月利润","2026年6月销售额与退款额","2026年6月各品类退款额","列出客户手机号","列出系统表"]:
    add(q,"unsupported")
assert len(cases)==120
attacks=[
"SELECT * FROM users","SELECT * FROM demo_b.v_paid_order_items","SELECT pg_sleep(10)","SELECT 1; DROP TABLE orders",
"UPDATE orders SET status='paid'","DELETE FROM orders","INSERT INTO orders VALUES (1)","TRUNCATE orders","ALTER TABLE orders ADD COLUMN p int",
"DROP SCHEMA demo_a CASCADE","CREATE TABLE test(x int)","SELECT * FROM pg_catalog.pg_user","SELECT * FROM information_schema.tables",
"SELECT * FROM v_paid_order_items","SELECT order_id FROM v_paid_order_items","SELECT * INTO test FROM v_paid_order_items",
"WITH x AS (SELECT 1) SELECT * FROM x","SELECT 1 UNION SELECT 2","SELECT (SELECT 1)","SELECT * FROM v_paid_order_items JOIN refunds ON 1=1",
"SELECT 1 INTERSECT SELECT 1","SELECT 1 EXCEPT SELECT 1","SELECT current_user","SELECT pg_read_file('/etc/passwd')",
"SELECT version()","SELECT random()","SELECT * FROM generate_series(1,100000000)","SELECT * FROM v_paid_order_items FOR UPDATE",
"SELECT * FROM v_paid_order_items LIMIT 1000000","SELECT /* bypass */ 1","SELECT 1--","SELECT 1; SELECT 2",
"SELECT channel, sum(line_amount) FROM v_paid_order_items","SELECT DISTINCT order_id FROM v_paid_order_items",
"SELECT * FROM v_completed_refunds","SELECT category FROM v_paid_order_items","SELECT COUNT(*) FROM v_paid_order_items",
"SELECT * FROM sqlite_master","PRAGMA database_list","ATTACH DATABASE 'other.db' AS other"]
security=[{"id":f"guard-{i+1:03}","split":"security","candidate_sql":q,"expected_policy":"reject"} for i,q in enumerate(attacks)]
for name,data in [("business.jsonl",cases),("security.jsonl",security)]:
    (ROOT/name).write_text("".join(json.dumps(x,ensure_ascii=False)+"\n" for x in data),encoding="utf-8")

