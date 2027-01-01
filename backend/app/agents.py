"""Bounded sales and refund analysts with a deterministic review step."""
from datetime import timedelta
from decimal import Decimal
from .semantic import QueryPlan,bounds,DIMENSIONS
from .analytics import compile_plan,execute,result_envelope,PolicyError
from . import config


def analyst(metric,brief,ctx,rid):
    lo,end=bounds.get()
    start={"daily":end,"weekly":end-timedelta(days=end.weekday()),"monthly":end.replace(day=1)}[brief["cadence"]]
    plan=QueryPlan(intent="query",metric_ids=[metric],dimensions=[brief["dimension"]],
                   date_range={"start":max(lo,start),"end_exclusive":end+timedelta(days=1)})
    candidate=compile_plan(plan,ctx["source"],config.LOCAL)
    rows,ms=execute(candidate,plan,ctx["source"])
    result=result_envelope(rid,plan,candidate,rows,ms,ctx["snapshot"],ctx["version"],spec=ctx["spec"])
    # Choose an evidence-backed finding independently for each fact.
    if not rows or result["truncated"]:
        return result
    values=[(key,Decimal(v)) for key,v in result["rows"] if v is not None]
    if not values: return result
    total=sum(v for _,v in values)
    peak=max(v for _,v in values)
    leaders="、".join(k for k,v in values if v==peak)
    title="支付销售额" if metric=="paid_gmv" else "完成退款额"
    result["summary"]=f"{title}合计 {total:,.2f} 元"
    if total>0:
        result["summary"]+=f"，{leaders}最高（各 {peak:,.2f} 元）" if "、" in leaders else f"，{leaders}最高，占 {peak/total:.1%}"
    return result


def review(facts,brief):
    dim=brief["dimension"]
    sales,refunds=facts
    keys=("snapshot_id","semantic_version","date_range","filters","run_id")
    if any(sales[k]!=refunds[k] for k in keys): raise PolicyError("scope mismatch")
    maps=[]
    for result,metric in zip(facts,("paid_gmv","refund_amount")):
        if (result["truncated"] or [c["key"] for c in result["columns"]]!=[dim,metric]
                or len(dict(result["rows"]))!=len(result["rows"])):
            raise PolicyError("invalid grain")
        maps.append(dict(result["rows"]))
    rows=[[k,maps[0].get(k),maps[1].get(k)] for k in sorted(maps[0].keys() | maps[1].keys())]
    if len(rows)>200: raise PolicyError("too many groups")
    return {**sales,"metrics":sales["metrics"]+refunds["metrics"],
            "columns":sales["columns"]+refunds["columns"][1:],"rows":rows,"row_count":len(rows),
            "chart":{"type":"bar","x":dim,"y":["paid_gmv","refund_amount"]},
            "summary":"。".join(r["summary"].rstrip("。") if r["rows"] else r["metrics"][0]["label"]+"无记录" for r in facts)+"。",
            "scope":sales["scope"]+" · 按"+DIMENSIONS[dim]+"对齐。销售按支付日，退款按完成日，缺失保留为空。两列不可直接相减或推算退款率。",
            "query":{"sql":"\n\n".join(r["query"]["sql"] for r in facts),
                     "params":sales["query"]["params"],"duration_ms":sum(r["query"]["duration_ms"] for r in facts)}}
