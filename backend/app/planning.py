"""Bounded analytical tasks. All evidence uses the same compiler and read-only guard."""
import json
from decimal import Decimal, ROUND_HALF_UP
from . import config
from .analytics import compile_plan, execute, result_envelope, QueryError
from .semantic import DIMENSIONS, FILTER_VALUES, QueryPlan
from .provider import clarify

MAX_STEPS = 3


def validate_task(plan, task):
    if not task or plan.intent != "query":
        return plan
    if (len(plan.metric_ids) != 1 or plan.order_by or plan.comparison or plan.limit != 200
            or len(plan.dimensions) > 1 or not set(plan.dimensions) <= FILTER_VALUES.keys()):
        return clarify("请只选择一个指标，取消排名和时间分组，可按一个业务维度比较。")
    if task["mode"] == "compare":
        if plan.date_range.model_dump() != task["main"]:
            return clarify("请明确本期与基期的月份。")
    elif plan.dimensions or "aov" in plan.metric_ids:
        return clarify("深度分析需要未分组的可加总指标，例如“深度分析六月销售额”。")
    return plan


def compare(current, base):
    def index(result):
        return {str(row[0]) if len(row)>1 else "合计": row[-1] for row in result["rows"]}
    a, b = index(current), index(base)
    items = []
    for key in sorted(a.keys() | b.keys()):
        delta = rate = None
        if a.get(key) is not None and b.get(key) is not None:
            original = Decimal(str(b[key]))
            diff = Decimal(str(a[key])) - original
            delta = str(diff)
            if original:
                rate = str((100*diff/original).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))+"%"
        items.append([key, b.get(key), a.get(key), delta, rate])
    return items


def explore(plan, anchor, fetch, notes):
    metric = plan.metric_ids[0]
    axes = [d for d in FILTER_VALUES if d not in {f.field for f in plan.filters}
            and not (d=="category" and metric in ("paid_orders","refund_amount"))]
    if not axes or not anchor["rows"] or anchor["rows"][0][0] is None:
        notes.append("没有可拆分的维度或有效总数，已停止分析。")
        return
    target = Decimal(str(anchor["rows"][0][0]))
    filters = [f.model_dump() for f in plan.filters]
    focus = ""
    for axis in axes[:MAX_STEPS]:
        label = DIMENSIONS[axis]
        evidence = fetch(f"{focus or '整体'}按{label}拆分", dimensions=[axis], filters=filters)
        rows = evidence["rows"]
        if (evidence["truncated"] or not rows or any(v is None or k not in FILTER_VALUES[axis] for k,v in rows)
                or sum(Decimal(str(v)) for _,v in rows) != target):
            notes.append(f"{focus}{label}拆分不完整或合计不符，已跳过该维度。")
            continue
        key, value = max(rows, key=lambda row:Decimal(str(row[1])))
        if len(rows)<2 or sum(Decimal(str(v))==Decimal(str(value)) for _,v in rows)>1:
            notes.append(f"{focus}{label}合计核对通过，没有唯一领先组。")
            continue
        notes.append(f"{focus or '整体'}按{label}核对通过，{key}最高（{value}）。")
        if focus:
            return
        focus, target = key, Decimal(str(value))
        filters = [*filters, {"field":axis,"op":"eq","value":key}]


def analyze(ctx, plan, anchor, node):
    task = ctx["analysis"]
    steps, notes = [], []
    output = {"mode":task["mode"],"steps":steps,"notes":notes}

    def fetch(title, **fields):
        if len(steps)>=MAX_STEPS:
            raise QueryError("analysis step budget exceeded")
        sub = QueryPlan.model_validate({**plan.model_dump(), **fields})
        def run():
            candidate = compile_plan(sub,ctx["source"],config.LOCAL)
            rows, ms = execute(candidate,sub,ctx["source"])
            result = result_envelope(anchor["run_id"],sub,candidate,rows,ms,ctx["snapshot"],ctx["version"])
            return {k:result[k] for k in ("date_range","columns","rows","truncated","filters","query")}
        step = node(f"analysis_{len(steps)+1}",run)
        steps.append({"title":title, **step})
        return step

    if task["mode"]=="compare":
        base = fetch("查询基期",date_range=task["baseline"])
        if anchor["truncated"] or base["truncated"] or len(anchor["rows"])+len(base["rows"])>200:
            notes.append("结果超出比较范围，未计算差额。请缩小分组范围。")
        else:
            output["rows"] = compare(anchor,base)
            notes.append("差额为本期减基期。任一期缺数时不计算差额，基期为零时不计算变化率。")
    else:
        explore(plan, anchor, fetch, notes)
    return output


def enrich(ctx, plan, result, node):
    from .retrieval import passages
    result = dict(result)
    if ctx.get("corrections"):
        result["corrections"] = ctx["corrections"]
    if ctx.get("analysis"):
        result["analysis"] = analyze(ctx,plan,result,node)
    if ctx["spec"].get("articles"):
        docs = passages(ctx["spec"],ctx["question"],metric_ids=plan.metric_ids)
        if docs:
            result["references"] = docs
    def size():
        return len(json.dumps(result,ensure_ascii=False).encode())
    if size()>256*1024:
        result.pop("references",None)
    if size()>256*1024:
        result.pop("corrections",None)
    if size()>256*1024:
        raise QueryError("analysis exceeds result budget")
    return result
