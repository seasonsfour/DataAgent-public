"""Deterministic findings derived exclusively from the final, visible rows."""
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import re

from .semantic import DIMENSIONS, METRICS, bounds


def scope_text(plan, question=""):
    end = plan.date_range.end_exclusive - timedelta(days=1)
    parts = [f"{plan.date_range.start} 至 {end}"]
    if re.search(r"最近|过去|近\s*\d+天|今[天年]|昨天|本[周月季年]|上个?[周月季]|这个[月季]", question):
        parts.append(f"相对日期以数据截至日 {bounds.get()[1]} 为准")
    for item in plan.filters:
        values = [item.value] if isinstance(item.value, str) else item.value
        parts.append(f"{DIMENSIONS[item.field]}为{'、'.join(values)}")
    if plan.order_by:
        first = plan.order_by[0]
        label = METRICS[first.field]["label"] if first.field in METRICS else DIMENSIONS[first.field]
        direction = "从高到低" if first.direction == "desc" else "从低到高"
        if plan.per_group:
            parts.append(f"按{label}{direction}，每个{DIMENSIONS[plan.dimensions[0]]}取前 {plan.per_group} 项")
        elif plan.position:
            parts.append(f"按{label}{direction}，取第 {plan.position} 名（同值按维度顺序）")
        else:
            parts.append(f"按{label}{direction}" + (f"取前 {plan.limit} 项" if plan.limit < 200 else ""))
    if plan.comparison=="share":
        parts.append("占比分母为筛选后所有展示分组的合计")
    return " · ".join(parts)


def _amount(value, metric):
    if value is None:
        return "暂无数据"
    unit = METRICS[metric]["unit"]
    suffix = {"CNY": "元", "CNY/单": "元/单"}.get(unit, unit)
    return f"{value:,} {suffix}"


def _percent(numerator, denominator):
    ratio = (100 * numerator / denominator).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{ratio}%"


def _bucket(value, plan):
    grain = plan.dimensions[0]
    start = date.fromisoformat(value)
    if grain == "day":
        return value
    if grain == "week":
        stop = start + timedelta(days=7)
    else:
        stop = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    lo = max(start, plan.date_range.start)
    hi = min(stop, plan.date_range.end_exclusive) - timedelta(days=1)
    return f"{lo} 至 {hi}"


def _series(plan, points, metric):
    points = sorted(points, key=lambda p: p[0])
    first, last = points[0], points[-1]
    text = f"{_bucket(first[0], plan)} 为 {_amount(first[1], metric)}"
    if len(points) == 1:
        return text + "，仅有一个有效时段"
    text += f"，{_bucket(last[0], plan)} 为 {_amount(last[1], metric)}"
    delta = last[1] - first[1]
    if not delta:
        return text + "，首尾持平"
    text += "，末期较首期" + ("增加 " if delta > 0 else "减少 ") + _amount(abs(delta), metric)
    if first[1] > 0:
        text += f"（{_percent(abs(delta), first[1])}）"
    return text


def _groups(plan, points, metric, complete):
    label = METRICS[metric]["label"]
    if len(points) == 1:
        name, value = points[0]
        return f"{name}的{label}为 {_amount(value, metric)}"
    high, low = max(v for _, v in points), min(v for _, v in points)
    if high == low:
        return f"{len(points)} 个分组的{label}均为 {_amount(high, metric)}"

    def names(value):
        labels = [name for name, v in points if v == value]
        shown = "、".join(labels[:2])
        if len(labels) > 2:
            shown += f"等 {len(labels)} 组"
        return shown, "并列" if len(labels) > 1 else ""

    leader, tie_high = names(high)
    last, tie_low = names(low)
    text = f"{leader}的{label}{tie_high}最高，为 {_amount(high, metric)}"
    additive = metric in {"paid_gmv", "units", "refund_amount"} or (
        metric == "paid_orders" and "category" not in plan.dimensions
    )
    if complete and additive and low >= 0 and high > 0:
        total = sum(v for _, v in points)
        share = _percent(high, total)
        qualifier = "各" if tie_high else ""
        text += f"，{qualifier}占所选范围的 {share}"
    return text + f"。{last}{tie_low}最低，为 {_amount(low, metric)}"


def _partial(plan, points, metric):
    """Describe the visible prefix without treating its last row as a global extreme."""
    label = METRICS[metric]["label"]
    first = plan.order_by[0] if plan.order_by else None
    if first and first.field == metric and plan.limit == 1:
        name, value = points[0]
        extreme = "最高" if first.direction == "desc" else "最低"
        return f"{name}的{label}{extreme}，为 {_amount(value, metric)}"
    count = min(3, len(points))
    values = "、".join(f"{name}（{_amount(v, metric)}）" for name, v in points[:count])
    if first and first.field == metric:
        order = "从高到低" if first.direction == "desc" else "从低到高"
        return f"按{label}{order}排列，前 {count} 项为{values}"
    return f"按表格顺序，{label}的前 {count} 个有效值为{values}"


def summarize(plan, rows, truncated):
    if not rows:
        if truncated:
            return "结果超过显示限制，请缩小日期范围或减少分组。"
        return "没有符合筛选条件的数据，请更换日期或调整筛选条件。"
    notes, findings = [], []
    if truncated:
        notes.append(f"结果已截断，以下仅描述展示的 {len(rows)} 行。")
    width = len(plan.dimensions)
    series = width == 1 and plan.dimensions[0] in {"day", "week", "month"}
    for index, key in enumerate(plan.metric_ids, width):
        label = METRICS[key]["label"]
        points = []
        for row in rows:
            if row[index] is None:
                continue
            name = " / ".join(str(x) for x in row[:width])
            if width == 1 and not series:
                name += "品类" if plan.dimensions[0] == "category" else DIMENSIONS[plan.dimensions[0]]
            points.append((name, Decimal(str(row[index]))))
        if not points:
            findings.append(f"{label}暂无数据。")
            continue
        if plan.comparison=="difference":
            finding = (f"{points[0][0]}与{points[1][0]}的{label}相差 {_amount(abs(points[0][1]-points[1][1]),key)}"
                       if len(points)==2 and not truncated else "两组数据不完整，无法计算差额")
        elif plan.comparison=="share":
            total=sum(v for _,v in points)
            finding = (f"{label}在所选分组中的占比为" + "、".join(f"{n} {_percent(v,total)}" for n,v in points)
                       if total and not truncated and len(points)==len(rows) else "数据不完整或合计为零，无法计算占比")
        elif plan.position:
            finding=f"{label}第 {plan.position} 名为{points[0][0]}，数值为 {_amount(points[0][1],key)}"
        elif plan.per_group:
            finding=f"按{DIMENSIONS[plan.dimensions[0]]}分别排名，每组最多展示 {plan.per_group} 项，共 {len(rows)} 行"
        elif not width:
            finding = f"{label}为 {_amount(points[0][1], key)}"
        elif truncated:
            finding = _partial(plan, points, key)
        elif series:
            finding = label + "在 " + _series(plan, points, key)
        else:
            finding = _groups(plan, points, key, len(points) == len(rows))
        findings.append(finding + "。")
        if len(points) != len(rows):
            findings.append(f"有 {len(rows) - len(points)} 行缺少该指标，未计入比较。")
    if "category" in plan.dimensions and "paid_orders" in plan.metric_ids:
        findings.append("同一订单可能包含多个品类，各品类订单数不可直接相加。")
    if series and plan.dimensions[0] in {"week", "month"}:
        a, b = plan.date_range.start, plan.date_range.end_exclusive
        partial = (a.weekday() != 0 or b.weekday() != 0) if plan.dimensions[0] == "week" else (a.day != 1 or b.day != 1)
        if partial:
            findings.append("首尾可能包含不完整时段，请按实际覆盖天数解读。")
    return "".join(notes + findings)
