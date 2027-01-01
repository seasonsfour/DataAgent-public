"""Conservative rewrites for retail questions and explicit dialogue references."""
import re
from datetime import date
from .periods import has_day_qualifier, parse_dates
from .semantic import bounds

PHRASES = {
    "客单价": r"(?:平均)?(?:每|一)(?:笔订单|单)(?:平均)?(?:花了?|支付了?|成交了?|卖了?)?多少钱|每单均价",
    "退款额": r"退(?:了|回|还)(?:了)?多少(?:钱|元)|退给客户的金额",
    "销售件数": r"卖(?:出|掉)?了?(?:多少|几)件(?:商品)?|售出(?:了)?多少件|售出数量",
    "订单数": r"(?:成交|支付|下|出了?)(?:了)?(?:多少|几)(?:笔|单)(?:订单)?|有几单",
    "销售额": r"(?:卖|成交|销售)(?:出|掉)?了?多少(?:钱|元)|卖了多少钱|卖货金额",
}


def normalize(text):
    for label, pattern in PHRASES.items():
        text = re.sub(pattern, label, text)
    return text


MONTH = re.compile(r"(?<!\d)(?:(\d{4})年)?(十二|十一|[一二三四五六七八九十]|\d{1,2})月份?")
RELATIVE = re.compile(r"(?:往|向)(前|后)(?:推|移)?(?:一|1)个?月")
REFER = re.compile(r"^(?:请|帮我)?(?:沿用|切回|回到|恢复|按|用)(上上|上|前两)轮(?:的)?(?:查询|结果|条件)?[，,、 ]*")
EXPLORE = re.compile(r"深度分析|深入分析|自动拆解|帮我拆解|逐层分析")
PAIR = re.compile(r"对比|比较|相比于?|相较于?|比起|(?<!占)比(?!例)|较(?=上|前|\d|[一二三四五六七八九十])|vs", re.I)
PRIOR_MONTH = r"(?:上个?|前(?:一|1)?个|前)月"
CURRENT = re.compile(r"本月|这个?月")
LINK = r"(?:和|与|跟|同|对比|比较|相比于?|相较于?|较|(?<!占)比起?)(?:一?下)?"
PRIOR = re.compile(LINK + PRIOR_MONTH + rf"|^{PRIOR_MONTH}(?=(?:对比|比较|相比|比)(?:一?下)?[呢？?。]*$)")
NAMED_BASE = re.compile(r"(?:和|与|跟|同|相比于?|相较于?|较|(?<![占对相])比起?)" + MONTH.pattern)
CHANGE = re.compile(r"变化(?:了?多少)?|差多少|差额|差值|相差|差距|增幅|增长率|增长了?多少|下降了?多少")


def move(period, offset):
    if not period:
        raise ValueError
    start, end = (date.fromisoformat(str(period[k])) for k in ("start", "end_exclusive"))
    if start.day != 1 or end.day != 1 or (end.year-start.year)*12+end.month-start.month != 1:
        raise ValueError
    year, month = divmod(start.year*12+start.month-1+offset, 12)
    return f"{year}年{month+1}月"


def comparison_anchor(q, target, previous):
    """Keep the original subject and filters, replacing only the reference month."""
    from .provider import VALUES
    # A different scope attached directly to the baseline cannot be represented
    # by the comparison engine, which reuses the main plan for both months.
    prefix, suffix = q[:target.start()], q[target.end():]
    if re.match(rf"的?(?:{VALUES})", suffix):
        # “本月和上月华东销售额” has one shared filter after the month pair.
        if re.search(VALUES, prefix) or not re.search(rf"(?:{MONTH.pattern}|{CURRENT.pattern})$", prefix):
            raise ValueError
    rest = prefix + suffix
    anchor = MONTH.search(rest) or CURRENT.search(rest)
    if anchor:
        main = parse_dates(anchor[0] if MONTH.fullmatch(anchor[0]) else "本月")
        # The snapshot's current month can be partial, unlike a named calendar month.
        rest = rest[:anchor.start()] + move(main, 0) + rest[anchor.end():]
    else:
        main = parse_dates(move(previous, 0))
        rest = "继续" + move(main, 0) + rest
    named = MONTH.search(target[0])
    base = parse_dates(named[0] if named else move(main, -1))
    if base == main:
        raise ValueError
    return rest, main, base


def comparison_pair(q, first, second):
    from .provider import VALUES
    between = q[first.end():second.start()]
    relation = re.search(r"和|与|、|跟|同|对比|比较|相比于?|相较于?|比起?|较|vs", between, re.I)
    if not relation or relation.end() != len(between):
        raise ValueError
    subject = between[:relation.start()]
    tail = q[second.end():]
    if re.search(VALUES, q[:first.start()] + subject) and re.search(VALUES, tail):
        raise ValueError
    year = first[1] or second[1] or bounds.get()[1].year
    main = parse_dates(f"{first[1] or year}年{first[2]}月")
    base = parse_dates(f"{second[1] or year}年{second[2]}月")
    if main == base:
        raise ValueError
    if relation[0] in ("和", "与", "、", "跟", "同") and main["start"] < base["start"]:
        main, base = base, main
    return q[:first.start()] + move(main, 0) + subject + tail, main, base


def prepare(ctx):
    """Derive bounded operations before running the ordinary single-query planner."""
    from .provider import dialogue_context
    decision = _prepare_turn(ctx)
    if decision or ctx.get("analysis") or not ctx.get("pending"):
        return decision

    # The database stores each original user message. Rebuild the comparison
    # behind a clarification, leaving the reply separate so a corrected filter
    # replaces the invalid one instead of being combined with it.
    previous, pending = dialogue_context(ctx["question"], ctx.get("previous"), ctx["pending"])
    for i in range(len(pending) - 1, -1, -1):
        turn = pending[i]
        if not (PAIR.search(turn["question"]) or CHANGE.search(turn["question"])
                or (i and PRIOR.search(pending[i-1]["question"]))):
            continue
        prior = dict(question=turn["question"], previous=previous, pending=pending[:i],
                     history=ctx.get("history", []))
        decision = _prepare_turn(prior)
        if decision:
            return decision
        if prior.get("analysis", {}).get("mode") == "compare":
            pending = prior["pending"] + [{**turn, "question": prior["question"]}] + pending[i+1:]
            ctx.update(previous=prior["previous"], pending=pending, analysis=prior["analysis"])
            break


def _prepare_turn(ctx):
    from .provider import restriction, clarify, RESET, has_metric
    q = ctx["question"]
    refusal = restriction(q)
    if refusal:
        return refusal
    q = normalize(re.sub(r"\s+", "", q))
    # A missing metric or date can be supplied without losing the task.
    pending = ctx.get("pending") or []
    if pending and not RESET.search(q) and not (EXPLORE.search(q) or PAIR.search(q)):
        prior = pending[-1]["question"]
        date_hint = r"[年月周季天日\d]|最近"
        metric_reply = has_metric(q) and not has_metric(prior) and not re.search(date_hint,q)
        date_reply = not has_metric(q) and re.search(date_hint,q) and not re.search(date_hint,prior)
        anchor_reply = (PRIOR.search(prior) and not (MONTH.search(prior) or CURRENT.search(prior))
                        and (MONTH.search(q) or CURRENT.search(q)))
        if anchor_reply:
            try:
                move((ctx.get("previous") or {}).get("date_range"), 0)
                anchor_reply = False
            except ValueError:
                # A previous day or partial month was not a usable anchor.
                anchor_reply = True
        if ((metric_reply or date_reply) and EXPLORE.search(prior)) or anchor_reply:
            refusal = restriction(prior)
            if refusal:
                return refusal
            q = normalize(re.sub(r"\s+", "", prior)) + "，" + q
            ctx["pending"] = pending[:-1]
    if re.search(r"还是|或者", q) and sum(name in q for name in [*PHRASES, "销量"]) > 1:
        return clarify("请选择一个指标，或用“和”明确需要同时查询的指标。")
    ref = REFER.match(q)
    if ref:
        index = 0 if ref[1] == "上" else 1
        if len(ctx["history"]) <= index:
            return clarify("当前会话没有对应的已确认查询，请补充完整的日期、指标和条件。")
        ctx["previous"], ctx["pending"] = ctx["history"][index], []
        q = q[ref.end():].strip("？。?!！")
        if not q:
            from .semantic import QueryPlan
            return QueryPlan.model_validate(ctx["previous"])
        q = "继续" + q
    previous = {} if RESET.search(q) else ctx.get("previous") or {}
    period = previous.get("date_range")
    explore = EXPLORE.search(q)
    shift = RELATIVE.search(q)
    comparing = PAIR.search(q) or CHANGE.search(q)
    if comparing:
        q = re.sub(r"今年(?=" + MONTH.pattern + ")", f"{bounds.get()[1].year}年", q)
        # “上月和本月” names two calendar months, independently of chat history.
        q = re.sub(rf"{PRIOR_MONTH}[和与跟同、](?:本月|这个?月)", "本月和上月", q)
    months = list(MONTH.finditer(q))
    relative = PRIOR.search(q) if comparing else None
    if comparing and not relative and len(months) == 1:
        relative = NAMED_BASE.search(q) or re.fullmatch(r"(?:对比|比较)(?:一?下)?" + MONTH.pattern + r"[呢？?。]*", q)
    pair = comparing and len(months) >= 2
    if sum(bool(x) for x in (explore, relative, shift, pair)) > 1:
        return clarify("请分开进行月份切换、两月比较和深度分析。")
    other_months = len(CURRENT.findall(q)) + len(re.findall(PRIOR_MONTH, q))
    if not relative and (PRIOR.search(q) or (other_months and other_months + len(months) > 1)):
        return clarify("请说明要比较的两个完整月份，例如“六月和上月比销售额”。")
    if comparing and not relative and re.search(r"上上个?月|(?:前|近|过去)[两一二三四五六七八九十\d]+个?月|个月前", q):
        return clarify("请明确两个完整的月份，例如“五月和六月的销售额差多少”。")
    if shift or relative or pair:
        try:
            # Check the original text before removing any dates. The monthly
            # comparison cannot represent days, partial periods or extra ranges.
            rest = RELATIVE.sub("", q) if shift else q
            if relative:
                rest = rest[:relative.start()] + rest[relative.end():]
                if len(MONTH.findall(rest)) + len(CURRENT.findall(rest)) > 1:
                    raise ValueError
                rest = CURRENT.sub("", rest)
            rest = MONTH.sub("", rest)
            if has_day_qualifier(q) or re.search(r"年|月|季|周|旬|最近|过去|[Qq]\d|以来|之前|以后|[-/]", rest):
                raise ValueError
            if shift:
                if months or len(RELATIVE.findall(q)) != 1:
                    raise ValueError
                q = "继续" + RELATIVE.sub(move(period, -1 if shift[1] == "前" else 1), q)
            else:
                if relative:
                    q, main, baseline = comparison_anchor(q, relative, period)
                else:
                    if len(months) != 2:
                        raise ValueError
                    q, main, baseline = comparison_pair(q, *months)
                q = CHANGE.sub("", PAIR.sub("", q))
                ctx["analysis"] = {"mode":"compare", "baseline":baseline, "main":main}
        except ValueError:
            return clarify("请选择快照内两个不同的完整月份，例如“对比5月和6月各渠道销售额”。月份平移需要先查一个完整月。")
    elif explore:
        ctx["analysis"] = {"mode":"explore"}
        q = EXPLORE.sub("", q)
        if not q.strip("一下呢？。?!！"):
            q = "汇总"
    ctx["question"] = q if (ref or shift or explore or pair or relative) else normalize(ctx["question"])
    return None
