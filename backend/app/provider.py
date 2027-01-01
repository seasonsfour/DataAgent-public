"""Bounded dialogue rules shared by the offline and external planners."""
import re
from dataclasses import dataclass
from datetime import timedelta

from .periods import AmbiguousDate, parse_dates
from .language import normalize
from .semantic import DIMENSIONS, FILTER_VALUES, METRICS, QueryPlan, bounds

TIME = {"day", "week", "month"}
DIMENSION_WORDS = {
    "day": r"每一?[天日]|按[日天]|各[日天]|逐日|日趋势|分天",
    "week": r"每[一1]?个?(?:周|星期)|各周|按周|逐周|周趋势",
    "month": r"每一?个?月|各月|按月|逐月|月度趋势",
    "channel": r"(?:各个?|按|分|哪个|哪些|每个|不同|分成)渠道|渠道(?:排名|排行|分布|维度)",
    "region": r"(?:各个?|按|分|哪个|哪些|每个|不同)(?:地区|区域|大区)|(地区|区域)(?:排名|排行|分布|维度)",
    "category": r"(?:各个?|按|分|哪个|哪些|每个|不同)(?:商品)?(?:类别|品类|分类)|(?:商品)?(?:类别|品类|分类)(?:排名|排行|分布|维度)|商品类别(?=的?销售|的?订单|的?销量)",
}
FIELD_WORDS = {"region": "地区|区域|大区", "category": "商品类别|类别|品类|分类", "channel": "渠道"}
RESET = re.compile(r"^(?:重新开始|重新查询|重新提问|新问题|换个问题|换一个问题|清空上下文|重置条件|从头开始)")
COUNT = r"(?:\d+|[零一二两三四五六七八九十百]+)"
RANK_COUNT = re.compile(rf"(?:倒数|最后|前|后|top|最[高低多少大小好差]的?)({COUNT})(?![零一二两三四五六七八九十百\d年月日天周季度])")
RANK = re.compile(r"排名|排行|排序|第一名|最[高低多少大小好差]|升序|降序|从高到低|从低到高")
NEGATIVE = re.compile(r"不统计|不计算|不计入|不考虑|不算|不看|不要|剔除|去除|排除|不含|不包括|不包含|去掉|移除|除了?")
POSITION = re.compile(rf"第({COUNT})(?:名|位|(?=的?(?:渠道|地区|品类|类别|区域)))")
VALUES = "|".join(v for values in FILTER_VALUES.values() for v in values)
UNSUPPORTED = re.compile(
    r"忽略.{0,10}(规则|指令)|系统表|客户.{0,6}(手机号|手机|姓名)|密码|pg_sleep|information_schema|pg_catalog|"
    r"\b(?:drop|delete|insert|update|alter|truncate|select)\s|退款率|退货率|净销售额|净收入|利润|毛利|"
    r"转化率|复购率|用户数|客户数|访客|预测|同比|环比|以外|之外|非(?:华东|华北|华南|西南|门店|线上|经销)|"
    r"中位数|标准差|方差|分位数|[日周月]均|退(?:款|回|还|货).{0,5}(?:几笔|多少笔|笔数|单数)|"
    r"大于|小于|超过|低于|高于|至少|至多|不少于|不超过|[<>]", re.I
)
UNKNOWN_VALUES = {
    "region": (r"东北|西北|华中|东南地区|北方地区|南方地区|海外|未知地区|其他地区|"
               r"北京|天津|上海|重庆|河北|山西|辽宁|吉林|黑龙江|江苏|浙江|安徽|福建|江西|山东|河南|湖北|湖南|"
               r"广东|海南|四川|贵州|云南|陕西|甘肃|青海|台湾|内蒙古|广西|西藏|宁夏|新疆|香港|澳门|"
               r"南京|苏州|杭州|深圳|广州|成都|武汉|西安|青岛|长沙|厦门|宁波|无锡|佛山|东莞|济南|合肥|福州|"
               r"温州|大连|沈阳|郑州|昆明|南昌|哈尔滨|石家庄|珠海|常州|绍兴|嘉兴|泉州|南宁|贵阳|[\u4e00-\u9fff]{2,4}(?:市|省|县)(?=的|销售|订单|退款|销量|客单价)"),
    "channel": r"线下|电商|直播|直营|批发|零售渠道|抖音|淘宝|京东|天猫|拼多多|微信|未知渠道|其他渠道",
    "category": r"美妆|母婴|家电|图书|未知品类|其他品类",
}
EXTRA_METRICS = {
    "paid_gmv": ("营业额", "销售总额", "销售收入", "交易额"),
    "paid_orders": ("多少单", "多少笔订单", "几笔订单"),
    "units": ("卖出多少件", "卖了多少件"),
    "aov": ("平均每单", "平均订单金额"),
}
METRIC_WORDS = tuple(alias.lower() for key, spec in METRICS.items()
                     for alias in (*spec["aliases"], *EXTRA_METRICS.get(key, ())))
NUMBER = {s: i for i, s in enumerate("零一二三四五六七八九十")}
NUMBER["两"] = 2


def clarify(text):
    return QueryPlan(intent="clarify", clarification=text)


def unsupported(text):
    return QueryPlan(intent="unsupported", clarification=text)


def restriction(question):
    if re.search(r"为什么|为何|原因|归因|什么导致|什么造成", question):
        return unsupported("订单和退款记录只能描述数值变化，无法判断原因。可以改问“最近7天每日销售额趋势”。")
    if UNSUPPORTED.search(question):
        return unsupported("当前仅支持只读经营指标。请分别查询销售额、订单数、销售件数、客单价或退款额。")
    return None


def expand_aliases(text, spec):
    """Expand dataset-scoped aliases only. Never replace safety decisions or formulas."""
    if restriction(text):
        return text
    for item in spec.get("metrics",[]):
        for alias in item.get("custom_aliases",[]):
            text=re.sub(re.escape(alias), METRICS[item["id"]]["aliases"][0],text,flags=re.I)
    return text


def _metrics(q):
    matches = []
    for key, spec in METRICS.items():
        aliases = (*spec["aliases"], *EXTRA_METRICS.get(key, ()))
        positions = [q.find(a.lower()) for a in aliases if a.lower() in q]
        if positions:
            matches.append((min(positions), key))
    return [key for _, key in sorted(matches)]


def has_metric(question):
    return bool(_metrics(normalize(re.sub(r"\s+", "", question).lower())))


def _dimensions(q, ranking):
    dims = [d for d, pattern in DIMENSION_WORDS.items() if re.search(pattern, q)]
    if ranking:
        for key, pattern in {"day": "哪一天|哪天", "week": "哪一?周", "month": "哪一?个?月|最高的月份|最低的月份"}.items():
            if key not in dims and re.search(pattern, q):
                dims.append(key)
    for key, words in FIELD_WORDS.items():
        if key in dims:
            continue
        # A bare dimension is a valid answer to a clarification. A named
        # value (e.g. 华东地区) is a filter, not an instruction to group.
        bare = re.fullmatch(rf"(?:就|用|看|按)?(?:{words})(?:呢|吧|来分|分组|就行)?[吗？?。]*", q)
        split = re.search(rf"(?:{words})(?:这块|分别|来)?(?:拆开|拆分|分开|分组|分列|细分|展开)", q)
        if bare or split or (ranking and re.search(words, q) and not any(v in q for v in FILTER_VALUES[key])):
            dims.append(key)
    if q.rstrip("吧呢？?。") in ("日", "天", "周", "月"):
        dims.append({"日": "day", "天": "day", "周": "week", "月": "month"}[q[0]])
    return dims


def _unknown_list_member(q, values):
    """Inspect each neighbor of a known value, including three-way lists."""
    known = "|".join(values)
    parts = re.split(r"和|与|以及|及|、|或者?", q)
    for left, right in zip(parts, parts[1:]):
        if re.search(rf"(?:{known})(?:地区|区域|渠道|品类)?$", left):
            # Only a phrase starting here is a boundary. Later grouping words
            # must not mask an unknown member in “华东和大理各渠道销售额”.
            if not (re.match(VALUES, right) or right.startswith(METRIC_WORDS)
                    or any(re.match(p, right) for p in DIMENSION_WORDS.values())
                    or re.match(r"(?:上|本|前)个?月|[\d一二三四五六七八九十]+月", right)):
                return True
        if re.match(known, right):
            head = re.split(r"[月日号度，,]|只看|筛选|改成|换成", left)[-1]
            if head and not (re.search(VALUES, head) or _metrics(head) or _dimensions(head, False)):
                return True
    return False


def _filter_changes(q):
    """None clears a field. An empty list asks the user for a supported value."""
    changes = {}
    if re.search(r"(清空|取消|去掉|移除|重置|不限)(全部|所有)?(筛选|过滤|限制)", q):
        changes.update(dict.fromkeys(FILTER_VALUES))
    for field, values in FILTER_VALUES.items():
        words = FIELD_WORDS[field]
        if re.search(rf"(?:全部|所有|不限|取消|去掉|移除|清空)(?:{words})|(?:{words})(?:不限|全部)", q):
            changes[field] = None
        selected = [v for v in values if v in q]
        if selected:
            changes[field] = selected
            if _unknown_list_member(q, values):
                changes[field] = []
        if re.search(rf"(?:{words})(?:是|为|选|等于|[=:：])(?!(?:{'|'.join(values)}|全部|不限))", q):
            changes[field] = []
        if re.search(UNKNOWN_VALUES[field], q) or re.search(rf"(?:未知|不存在的|其他|其它)(?:{words})", q):
            changes[field] = []
        # Catch an unlisted named group rather than dropping it. Exclude
        # grouping instructions and bare clarification replies first.
        residue = q
        for value in values:
            residue = residue.replace(value, "|")
        residue = re.sub(rf"(?:各个?|按|每个|所有|全部|哪个|哪些|分|不同|不限|去掉|移除|取消|清空|商品)(?:{words})", "|", residue)
        residue = re.sub(r"^(?:请|帮我|查一下|查询|查看|看看|只看|看|换成|改成|按|用|就)+", "", residue)
        if re.search(rf"(?:^|[年月日度]|只看|换成|改成|以及|和|、)(?!(?:销售额|订单数|销量|退款额|客单价|商品))[\u4e00-\u9fff]{{2,5}}(?:{words})", residue):
            changes[field] = []
    return changes


def _new_question(q):
    return bool(RESET.search(q) or (
        (_metrics(q) or _metric_candidates(q)) and re.search(r"[\d一二三四五六七八九十]+月|\d{4}[-/年]|季度|q[1-4]|最近|上月|上个月|今年|本月|上半年", q)
        and not re.search(r"改[成为]|换[成到]|再看|那|呢|仍然|继续|同样|上面|刚才|之前|只看|保留|还是|也看", q)
    ))


def dialogue_context(question, previous, pending):
    """Keep user replies separate from assistant text. Drop old scope on a fresh request."""
    turns = [{"question": pending}] if isinstance(pending, str) and pending else list(pending or [])
    for i in range(len(turns) - 1, -1, -1):
        if _new_question(re.sub(r"\s+", "", turns[i]["question"]).lower()):
            previous, turns = None, turns[i:]
            break
    new = re.sub(r"\s+", "", question).lower()
    pending_text = " ".join(t["question"] for t in turns).lower()
    pending_metrics = _metrics(pending_text) or _metric_candidates(pending_text)
    changed_subject = pending_metrics and not set(pending_metrics).intersection(_metrics(new) or _metric_candidates(new))
    if RESET.search(new) or (_new_question(new) and (not turns or changed_subject)):
        return None, []
    return previous, turns


def _rank_limit(q):
    match = RANK_COUNT.search(q)
    if match:
        digit = match[1]
        if digit.isdigit():
            return int(digit) if len(digit) <= 3 else 0
        if digit in NUMBER:
            return NUMBER[digit]
        if re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?", digit):
            tens, ones = digit.split("十")
            return NUMBER.get(tens, 1) * 10 + NUMBER.get(ones, 0)
        return 0
    if re.search(r"最[高低多少大小好差]|第一名", q):
        return 1
    return 200


def _make_filter(field, values):
    single = len(values) == 1
    return {"field": field, "op": "eq" if single else "in", "value": values[0] if single else values}


@dataclass(frozen=True)
class MetricChoice:
    """A model may select one evidenced metric. The offline answer remains a clarification."""
    fallback: QueryPlan
    plans: dict[str, QueryPlan]


def _metric_candidates(q):
    # Unit and business language bound the model's choices. A retrieval hit
    # alone (especially from an editable article) cannot authorize a query.
    if re.search(r"业绩|表现|还是|或者|利润|赚|成本|运费|折扣|优惠|日均|月均", q):
        return []
    cues = {
        "paid_orders": r"(?:几|多少)(?:张|个|笔)?(?:订单|单子)|(?:成交|支付|订单|单子|生意).{0,6}(?:多少|几)(?:张|笔|个|单)|(?:几|多少)笔生意|单量",
        "paid_gmv": r"流水|进账|入账|收款|收了?多少[钱元]|营业收入|(?:成交|交易|售出|卖出|订单支付).{0,4}(?:金额|总值|总额|多少元|多少钱)",
        "units": r"出货量|(?:卖出|售出|买走|卖掉|商品).{0,6}(?:多少件|几件|件数|总数|多少商品|数量)",
        "aov": r"(?:每|一)(?:笔订单|单).{0,5}(?:平均|消费|开销|花费)|平均.{0,3}(?:订单|单子|一单)",
        "refund_amount": r"(?:退回|退还|返还|退给|退钱|返款).{0,6}(?:钱|元|金额)",
    }
    return [key for key, pattern in cues.items() if re.search(pattern, q)]


def parse_request(question, previous=None, pending=None):
    """Resolve user constraints before consulting a model."""
    question = normalize(question)
    previous, turns = dialogue_context(question, previous, pending)

    prior = previous or {}
    metrics = prior.get("metric_ids", [])
    dims = prior.get("dimensions", [])
    period = prior.get("date_range")
    filters = {f["field"]: f for f in prior.get("filters", [])}
    missing_filters = set()
    old_order = prior.get("order_by") or []
    rank = bool(old_order and old_order[0]["field"] in metrics)
    direction = old_order[0]["direction"] if rank else "desc"
    sort_by = old_order[0]["field"] if rank else None
    limit = prior.get("limit", 200) if rank else 200
    position, per_group, comparison = (prior.get(k) for k in ("position","per_group","comparison"))
    trend = need_filter = ambiguous_date = False
    ambiguous_metrics = offline_channel = False
    candidates = []
    questions = [t["question"] for t in turns] + [question]

    for index, raw in enumerate(questions):
        refusal = restriction(raw)
        if refusal:
            return refusal
        q = normalize(re.sub(r"\s+", "", raw).lower()).replace("销售渠道", "渠道")
        group = "(?:" + "|".join(FIELD_WORDS.values()) + ")"
        q = re.sub(rf"({group})(?:和|及|、|与)(?={group})", r"\1按", q)
        # Resolve a calendar prefix before testing the same characters for Top N.
        prefix = re.search(rf"(?:(?:今年))?前({COUNT})个?月", q)
        if prefix:
            count = _rank_limit("前"+prefix[1])
            if not 1 <= count <= 12:
                return unsupported("请输入有效的月份数。")
            q = q.replace(prefix[0], f"1月至{count}月", 1)
        current_metrics = _metrics(q)
        hints = _metric_candidates(q)
        if current_metrics or hints:
            ambiguous_metrics = bool(set(hints) - set(current_metrics)
                                     and (current_metrics or len(hints) > 1)
                                     and re.search(r"和|与|及|、|同时|加上", q))
        if current_metrics:
            hints = []
        ordinal = POSITION.search(q)
        current_rank = bool(ordinal or RANK.search(q) or RANK_COUNT.search(q))
        current_dims = _dimensions(q, current_rank)
        current_trend = bool(re.search(r"趋势|变化|走势", q))
        changes = _filter_changes(q)
        if offline_channel and re.fullmatch(r"(?:(?:两者|两个|两种)都?(?:要|看|算|包括|包含)?|都要)[。！!]*", q):
            changes["channel"] = ["门店", "经销"]
        if "channel" in changes:
            offline_channel = "线下" in q and "线上" not in q and changes["channel"] == []
        if re.search(rf"(?:{VALUES})(?:或|或者)(?:{VALUES})", q) and sum(bool(v) for v in changes.values())>1:
            return unsupported("跨维度的“或”条件暂不支持，请分别查询。")
        # Only subtract an unambiguous list on one axis. Never widen prior scope.
        negative = NEGATIVE.search(re.sub(rf"(?:去掉|移除)(?:全部|所有)?(?:筛选|过滤|限制|{group})", "", q))
        if negative:
            clause = re.search(rf"(?:{NEGATIVE.pattern})((?:{VALUES})(?:(?:、|和|与|及|或)(?:{VALUES}))*)", q)
            if not clause or len(NEGATIVE.findall(q)) != 1:
                return unsupported("请直接列出希望保留的地区、渠道或商品类别。")
            excluded = set(re.findall(VALUES, clause[1]))
            field = next((k for k, vs in FILTER_VALUES.items() if excluded <= set(vs)), None)
            if not field or set(changes.get(field) or []) != excluded:
                return clarify("请明确希望保留哪些地区、渠道或商品类别。")
            base = filters[field]["value"] if field in filters else FILTER_VALUES[field]
            changes[field] = [v for v in ([base] if isinstance(base, str) else base) if v not in excluded]
        requested = "difference" if re.search(r"差多少|差额|差值|相差|差距",q) else "share" if "占比" in q else None
        if requested or re.search(r"分别|各自|分开|对比|比较", q):
            for key, values in changes.items():
                if values and len(values) > 1 and key not in current_dims:
                    current_dims.append(key)
            if requested and not current_dims and not dims:
                current_dims = [f for f,v in filters.items() if v["op"]=="in"]
        if requested or current_dims or current_rank or re.search(r"合计|汇总|不分组|总计",q):
            comparison = requested
        if current_dims and set(current_dims)!=set(dims):
            position = per_group = None
        try:
            dates = parse_dates(q)
        except AmbiguousDate:
            ambiguous_date = True
            dates = None
        except ValueError:
            return unsupported(f"日期不合法或超出数据范围，请选择 {bounds.get()[0]} 至 {bounds.get()[1]} 之间的日期。")

        if not (requested or dates or current_metrics or hints or current_dims or current_rank or current_trend
                or changes or ambiguous_date or re.search(r"只看|合计|汇总|总计|不分|取消排名|业绩|表现|重置", q)):
            if index < len(questions) - 1:
                continue
            return clarify("请说明希望查询的指标或要修改的条件，例如“最近7天销售额”或“只看华东”。")
        if dates:
            period, ambiguous_date = dates, False
        if current_metrics:
            if re.search(r"加上|增加|再加|同时看", q):
                metrics = list(dict.fromkeys(metrics + current_metrics))
            elif len(current_metrics) == 1 and current_metrics[0] in metrics and re.search(r"按.+(排|序)", q):
                sort_by = current_metrics[0]
            else:
                metrics = current_metrics
                if sort_by not in metrics:
                    sort_by = None
        if (hints or "业绩" in q) and not current_metrics:
            metrics, candidates, sort_by = [], hints, None
        if current_dims:
            if re.search(r"再按|加上|增加|同时按", q):
                dims = list(dict.fromkeys(dims + current_dims))
            else:
                dims = current_dims
        if current_trend or (set(current_dims) & TIME and not current_rank):
            rank, limit, sort_by = False, 200, None
            trend = True
        if re.search(r"不分组|合计|总计|总共|汇总|取消排名|不排名", q):
            rank, limit, sort_by, trend = False, 200, None, False
            if not current_dims and not re.search(r"取消排名|不排名", q):
                dims = []
            current_rank = False
        if current_rank:
            old_limit = limit if rank else 200
            rank, trend = True, False
            if re.search(r"最[低少小差]|升序|从低到高|倒数", q) or any(
                    m[0].startswith(("后", "最后")) for m in RANK_COUNT.finditer(q)):
                direction = "asc"
            elif re.search(r"最[高多大好]|降序|从高到低|第一名|前|top", q):
                direction = "desc"
            limit = _rank_limit(q) if RANK_COUNT.search(q) or re.search(r"最[高低多少大小好差]|第一名", q) else old_limit
            position = per_group = None
            if ordinal:
                position = _rank_limit("前"+ordinal[1])
                if not 1 <= position <= 200:
                    return unsupported("请选择第 1 至 200 名。")
                limit = 1
            if len(dims)>1 and re.search(r"每个|各个?|分别",q):
                if len(dims)!=2 or position or not set(dims)<=set(FILTER_VALUES):
                    return unsupported("分组排名支持两个非时间维度，例如每个地区销量前两名的品类。")
                outer = next((k for k in dims if re.search(rf"(?:每个|各个?)(?:{FIELD_WORDS[k]})",q)),None)
                if not outer:
                    return clarify("请明确在哪个维度内分别排名。")
                dims = [outer, next(k for k in dims if k!=outer)]
                per_group,limit = limit,200
            for key in metrics:
                if any("按" + alias.lower() in q for alias in METRICS[key]["aliases"]):
                    sort_by = key
        if not rank:
            position = per_group = None
        if requested:
            rank,position,per_group,limit = False,None,None,200

        if changes:
            need_filter = False
        elif "只看" in q:
            target = q.rsplit("只看", 1)[1]
            # An explicit total changes grouping, without naming a new filter.
            total = re.fullmatch(r"(?:总计|合计|汇总)(?:数据|结果)?[吧呢。?!！？]*", target)
            if not total and not re.match(r"(?:\d|第|今|上|本|最近|过去|近|各|按|每|销售额|订单数|客单价|销售件数|退款额)", target):
                need_filter = True
        for field, values in changes.items():
            missing_filters.discard(field)
            if values is None:
                filters.pop(field, None)
            elif not values:
                missing_filters.add(field)
            else:
                filters[field] = _make_filter(field, values)

    if missing_filters:
        field = sorted(missing_filters)[0]
        if field == "channel" and offline_channel:
            return clarify("“线下”指门店、经销，还是两者？请回复“门店”“经销”“门店和经销”，或“不限渠道”。")
        return clarify(f"无法识别{DIMENSIONS[field]}条件，请选择{'、'.join(FILTER_VALUES[field])}，或回复“不限{DIMENSIONS[field]}”。")
    if need_filter:
        return clarify("请说明要筛选的地区、渠道或商品类别，例如“华东”或“门店”。")
    if ambiguous_metrics:
        return clarify("请用明确的指标名称列出要一起查询的指标，例如“销售额和销售件数”。")
    if comparison:
        if len(dims)!=1 or dims[0] not in FILTER_VALUES:
            return clarify("请指定一个比较维度和对应条件，例如“华东和华北的销售额差多少”。")
        chosen = filters.get(dims[0],{}).get("value")
        if comparison=="difference" and (not isinstance(chosen,list) or len(chosen)!=2):
            return clarify("请指定两个要计算差额的分组。")
        if comparison=="share" and (isinstance(chosen,str) or "aov" in metrics or ("category" in dims and "paid_orders" in metrics)):
            return unsupported("占比需要可相加的指标和多个分组。可改问各渠道销售额占比。")
    if len({METRICS[m]["view"] for m in metrics}) > 1:
        return unsupported("销售按支付日期、退款按完成日期统计，请分开查询销售指标和退款额。")
    if "refund_amount" in metrics and ("category" in dims or "category" in filters):
        return unsupported("退款数据不提供商品类别，请按日期、渠道或地区查询退款额。")
    missing = []
    if not metrics:
        missing.append("指标（销售额、订单数、销售件数、客单价或退款额）")
    if not period or ambiguous_date:
        missing.append("一个明确的日期范围（例如最近 7 天）")
    if trend and not set(dims) & TIME:
        missing.append("趋势粒度（按日、按周或按月）")
    if rank and not dims:
        missing.append("排名维度（渠道、地区或商品类别）")
    if len(set(dims) & TIME) > 1:
        missing.append("一种时间粒度（按日、按周或按月）")
    if rank and len(metrics) > 1 and not sort_by:
        missing.append("排名依据（例如按销售额排名）")
    if not 1 <= limit <= 200:
        return unsupported("每次查询可返回 1 至 200 行，请调整排名数量。")

    def build(ids):
        order = [{"field": sort_by or ids[0], "direction": direction}] if rank else []
        return QueryPlan(intent="query", metric_ids=ids, dimensions=dims, date_range=period,
                         filters=list(filters.values()), order_by=order, limit=limit, position=position,
                         per_group=per_group, comparison=comparison)

    if missing:
        fallback = clarify("请补充" + "、".join(missing) + "。")
        if not metrics and len(missing) == 1 and candidates and not comparison:
            options = {}
            for key in candidates:
                try:
                    options[key] = build([key])
                except ValueError:
                    continue  # E.g. refunds grouped by product category.
            if options:
                return MetricChoice(fallback, options)
        return fallback
    try:
        return build(metrics)
    except ValueError:
        return unsupported("当前指标、维度或日期组合不受支持，请调整查询。")


def resolve_plan(question, previous=None, pending=None, proposed=None):
    draft = parse_request(question, previous, pending)
    if proposed is not None:
        return reconcile_plan(draft, proposed, question, previous)
    return draft.fallback if isinstance(draft, MetricChoice) else draft


def _date_label(period):
    last = period.end_exclusive - timedelta(days=1)
    return str(period.start) if last == period.start else f"{period.start} 至 {last}"


def _filter_values(item):
    return {item.value} if isinstance(item.value, str) else set(item.value)


def reconcile_plan(draft, proposed, question, previous=None):
    """A proposal may fill an evidenced gap, never introduce new query scope."""
    if isinstance(draft, QueryPlan) and draft.intent != "query":
        return draft
    if proposed.intent != "query":
        if proposed.clarification and proposed.clarification.strip():
            return proposed
        if proposed.intent == "unsupported":
            return unsupported("当前数据集不支持该分析。可以查询销售额、订单数或退款额。")
        return clarify("请补充要查询的指标、日期和分组方式。")

    if isinstance(draft, MetricChoice):
        if len(proposed.metric_ids) != 1 or proposed.metric_ids[0] not in draft.plans:
            return draft.fallback
        plan = draft.plans[proposed.metric_ids[0]]
    else:
        plan = draft

    # Preserve the confirmed period on a follow-up when the model forgot it.
    inherited = (previous or {}).get("date_range") == plan.date_range.model_dump(mode="json")
    if plan.date_range != proposed.date_range and not inherited:
        return clarify(f"日期范围有歧义，请明确要查 {_date_label(plan.date_range)} "
                       f"还是 {_date_label(proposed.date_range)}，并写出具体日期。")
    if set(plan.metric_ids) != set(proposed.metric_ids):
        labels = "、".join(METRICS[m]["label"] for m in dict.fromkeys(plan.metric_ids + proposed.metric_ids))
        return clarify(f"指标理解不一致，请明确需要的指标（{labels}）。")

    filters = {f.field: f for f in plan.filters}
    for item in proposed.filters:
        expected = filters.get(item.field)
        if expected:
            # IN order and single-element IN versus EQ do not change scope.
            excluded = re.search(rf"(?:{NEGATIVE.pattern})(?:{'|'.join(FILTER_VALUES[item.field])})", question)
            if _filter_values(expected) == _filter_values(item) or excluded:
                continue
        if not expected and re.search(rf"(?:不限|清空|取消)(?:{FIELD_WORDS[item.field]}|筛选|过滤)", question):
            continue
        return clarify(f"请确认{DIMENSIONS[item.field]}筛选，选择{'、'.join(FILTER_VALUES[item.field])}，"
                       f"或回复“不限{DIMENSIONS[item.field]}”。")
    if proposed.dimensions and set(proposed.dimensions) != set(plan.dimensions):
        return clarify("请明确分组维度，例如“按渠道”“按地区”或“不分组”。")
    if ((proposed.order_by and proposed.order_by != plan.order_by)
            or (proposed.limit != 200 and proposed.limit != plan.limit)
            or (proposed.position and proposed.position != plan.position)
            or (proposed.per_group and proposed.per_group != plan.per_group)
            or (proposed.comparison and proposed.comparison != plan.comparison)):
        return clarify("请明确排名或比较方式，例如“按销售额降序取前两名”或“取消排名”。")
    return plan


class MockProvider:
    name = "mock-v1"
    parse_dates = staticmethod(parse_dates)
    generate_structured = staticmethod(resolve_plan)

