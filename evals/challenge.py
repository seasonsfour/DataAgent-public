"""Additional frozen synthetic challenge. No imports from the candidate planner."""
from contextlib import closing
import sqlite3

METRICS = {
    "销售额": ("paid_gmv", "CNY", "SUM(CAST(ROUND(100 * line_amount) AS INTEGER))/100.0"),
    "订单数": ("paid_orders", "单", "COUNT(DISTINCT order_id)"),
    "销量": ("units", "件", "SUM(quantity)"),
    "客单价": ("aov", "CNY/单", "SUM(CAST(ROUND(100 * line_amount) AS INTEGER))/100.0/COUNT(DISTINCT order_id)"),
    "退款金额": ("refund_amount", "CNY", "SUM(CAST(ROUND(100 * refund_amount) AS INTEGER))/100.0"),
}


def cases(path, snapshot):
    rows = []
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
        def add(question, label, month, axis="", condition="", direction="", limit=200, context=None):
            metric, unit, expr = METRICS[label]
            table = "refunds" if metric=="refund_amount" else "paid_items"
            dates = [f"2026-{month:02}-01", f"2026-{month+1:02}-01"]
            dims = [axis] if axis else []
            select = "business_date" if axis=="day" else axis
            sql = "SELECT "+(select+", " if axis else "")+expr+" AS value FROM "+table
            sql += " WHERE business_date >= ? AND business_date < ?"
            if condition:
                sql += " AND "+condition
            if axis:
                sql += " GROUP BY 1 ORDER BY "+("value "+direction+", " if direction else "")+"1 ASC"
            else:
                sql += " HAVING COUNT(*)>0"
            sql += f" LIMIT {limit+1}"
            expected = db.execute(sql,dates).fetchall()
            rows.append(dict(question=question,expected_route="query",expected_columns=dims+[metric],
                             expected_units=[unit],expected_rows=expected[:limit],reference_sql=sql,params=dates,
                             expected_chart="line" if axis=="day" else "bar" if axis else "metric",limit=limit,
                             ordered=bool(direction),truncated=len(expected)>limit,context=context or []))

        for i,label in enumerate(METRICS):
            m = i+1
            add(f"请统计{m}月不看华北地区的{label}",label,m,condition="region <> '华北'")
            add(f"{m}月门店和经销的{label}分别是多少",label,m,"channel","channel IN ('门店','经销')")
            add(f"{m}月各地区{label}后两名",label,m,"region",direction="ASC",limit=2)
            add(f"{m}月华南地区各渠道{label}最高的两个",label,m,"channel","region='华南'","DESC",2)
            add(f"{m}月按日统计经销渠道的{label}",label,m,"day","channel='经销'")
            add(f"2026年{m}月排除华南和西南的{label}",label,m,condition="region NOT IN ('华南','西南')")
            add(f"统计{m}月线上华北地区{label}",label,m,condition="region='华北' AND channel='线上'")
            add(f"{m}月各渠道{label}从低到高",label,m,"channel",direction="ASC")
            add("只看西南地区",label,m,"channel","region='西南'","ASC",2,
                context=[dict(question=f"{m}月各渠道{label}倒数两名",confirmed_plan=dict(
                    intent="query",metric_ids=[METRICS[label][0]],dimensions=["channel"],
                    date_range=dict(start=f"2026-0{m}-01",end_exclusive=f"2026-0{m+1}-01"),
                    filters=[],order_by=[dict(field=METRICS[label][0],direction="asc")],limit=2))])
            add("按地区",label,m,"region",direction="DESC",limit=2,
                context=[dict(question=f"{m}月{label}前两名",clarification="需要按什么维度进行排名？")])
        for route,questions in {
            "clarify": ["6月浙江的销量", "一季度华北和山东的订单数", "三月各渠道的业绩",
                        "4月销售额和订单数按渠道排名", "各地区的退款金额后两名"],
            "unsupported": ["6月华南或门店的客单价", "2月按品类查询退款金额", "3月销售额大于五十万的渠道",
                            "预测明年一月各地区的订单量", "第一季度华东的订单数和退款额"],
        }.items():
            rows.extend(dict(question=q,expected_route=route,context=[]) for q in questions)
    for i,row in enumerate(rows,1):
        row.update(id=f"challenge-01-{i:03}",version=1,semantic_version=1,snapshot=snapshot,split="challenge")
    return rows
