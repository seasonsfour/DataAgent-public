"""Resolve explicit business dates before inheriting a previous range."""
import calendar
import re
from datetime import date, timedelta

from .semantic import bounds

DAY = timedelta(days=1)
_CN_DIGITS = "零一二三四五六七八九"
_CN_NUMBER = r"[零〇一二两三四五六七八九十]+"
_TO = r"(?:至|到|[~～—–－-])"
_POINT = r"(?<!\d)(?:(\d{4})年)?(\d{1,2})月份?的?(\d{1,2})"
_DAY_END = r"(?![\d月年周天点时个:：])日?"
_DAYS = re.compile(_POINT + "日?" + _TO + r"(?:(\d{4})年)?(?:(\d{1,2})月)?(\d{1,2})" + _DAY_END)
_MONTH_PART = re.compile(r"(?<!\d)(\d{1,2})月份?的?(?:([上中下])旬|(前|后|最后|第)(\d+)[天日])")
_RELATIVE_MONTH = r"上个?月|本月|这个?月"
_RELATIVE_PERIOD = re.compile(
    rf"{_RELATIVE_MONTH}|上周|本周|下周|今天|昨天|前天|明天|(?:最近|过去|近)\d+天|本季度|这个季度|上个?季度"
)
_DAY_HINT = re.compile(
    rf"(?:\d+|{_CN_NUMBER})(?:日|号|天|个?(?:周|星期))|\d{{4}}[-/]\d+[-/]\d+|"
    rf"月{_CN_NUMBER}{_TO}(?:\d|{_CN_NUMBER})|"
    r"月份?的?(?:\d|初|中|底|末|首|尾|最后|[上下前后]半|以来|[之以][前后]|起)|[上中下]旬|[上下前后]半个?月|"
    r"周[一二三四五六日天末]|星期[一二三四五六日天]|工作日|节假日|双休日|"
    r"今天|昨天|前天|明天|上周|本周|下周|最近|近期"
)


class AmbiguousDate(ValueError):
    pass


def _date_text(question):
    # 哪一天/每一周 request a grouping, not a one-day or one-week interval.
    q = re.sub(r"\s+", "", question)
    return re.sub(r"(哪|每|各)[一1]个?(?=天|日|周|星期)", r"\1", q)


def has_day_qualifier(question: str) -> bool:
    """Reject sub-month conditions before a month-only comparison drops them."""
    return bool(_DAY_HINT.search(_date_text(question)))


def _calendar_number(match):
    word = match[0].replace("两", "二").replace("〇", "零")
    if "十" not in word:
        if len(word) != 1:
            raise AmbiguousDate()
        return str(_CN_DIGITS.index(word))
    tens, _, units = word.partition("十")
    if len(tens) > 1 or len(units) > 1 or "十" in units:
        raise AmbiguousDate()
    return str(10 * _CN_DIGITS.index(tens or "一") + _CN_DIGITS.index(units or "零"))


def _normalize_dates(question):
    q = _date_text(question)
    q = re.sub(r"(?<!\d)(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?!\d)日?", r"\1年\2月\3日", q)
    q = re.sub(r"(?<!\d)(\d{4})[-/](\d{1,2})(?!\d)", r"\1年\2月", q)
    q = re.sub(_CN_NUMBER + rf"(?=[月日号天]|{_TO}[\d一二三四五六七八九十])", _calendar_number, q)
    # Date ranges may omit 日 at both ends, as in 六月一到七.
    q = re.sub(rf"(?<={_TO}){_CN_NUMBER}", _calendar_number, q)
    return re.sub(r"(?<=\d)号", "日", q)


def parse_dates(question):
    q = _normalize_dates(question)
    MIN_DATE,MAX_DATE=bounds.get()
    year = MAX_DATE.year

    def span(start, end):
        if not MIN_DATE <= start <= end <= MAX_DATE:
            raise ValueError("outside snapshot")
        return {"start": start, "end_exclusive": end + DAY}

    def months(y1, m1, y2, m2):
        return span(date(y1, m1, 1), date(y2, m2, calendar.monthrange(y2, m2)[1]))

    def check_remainder(match):
        # A match must account for the entire date condition, even when a
        # second day or range is written without repeating its month or year.
        rest = q[:match.start()] + "|" + q[match.end():]
        if (has_day_qualifier(rest) or re.search(r"\d+月|(?:上|本|这个)月|上个月|季度|[Qq]\d", rest)
                or re.search(r"(?:截至|截止到?|至)\||\|(?:以来|[之以]?[前后]|起|至|到\d|[-~～—–－])", rest)):
            raise AmbiguousDate()

    if any(word in q for word in ("去年", "明年", "上年度", "前年", "下个月")):
        raise ValueError("outside snapshot")
    # Explicit comparisons are separated by language.prepare. A single query
    # must not silently choose one of two different periods.
    relative = _RELATIVE_PERIOD.findall(q)
    if len(relative) > 1 or (relative and re.search(r"\d+月|第?[一二三四\d]季度|[Qq]\d", q)):
        raise AmbiguousDate()
    # Resolve the calendar month first so “上个月前七天” also handles January.
    named = re.search(rf"(?:{_RELATIVE_MONTH})(?=的?(?:\d|[上中下]旬|前|后|最后|第))", q)
    if named:
        anchor = MAX_DATE.replace(day=1) - DAY if named[0].startswith("上") else MAX_DATE
        q = q[:named.start()] + f"{anchor.year}年{anchor.month}月" + q[named.end():]
    years = {int(y) for y in re.findall(r"(\d{4})(?=年|[-/]\d|[Qq])",q)}
    if any(y<MIN_DATE.year or y>MAX_DATE.year for y in years):
        raise ValueError("outside snapshot")
    if len(years)==1:
        year=next(iter(years))
    days = _DAYS.search(q)
    if days:
        check_remainder(days)
        y1, m1, d1, y2, m2, d2 = days.groups()
        return span(date(int(y1 or year), int(m1), int(d1)),
                    date(int(y2 or year), int(m2 or m1), int(d2)))
    if len(years)>1: raise AmbiguousDate()
    # A complete numeric date can also be written as 2026年6月1.
    day = re.search(_POINT + _DAY_END, q)
    if day:
        check_remainder(day)
        point = date(year, int(day[2]), int(day[3]))
        return span(point, point)

    part = _MONTH_PART.search(q)
    if part:
        check_remainder(part)
        month, third, kind, count = part.groups()
        month = int(month)
        last = calendar.monthrange(year, month)[1]
        if third:
            first_day, last_day = {"上": (1, 10), "中": (11, 20), "下": (21, last)}[third]
        else:
            n = int(count)
            if not 1 <= n <= last:
                raise ValueError("invalid day count")
            first_day, last_day = {"前": (1, n), "第": (n, n)}.get(kind, (last - n + 1, last))
        return span(date(year, month, first_day), date(year, month, last_day))
    pair = re.search(r"(?<!\d)(\d{1,2})月?" + _TO + r"(?:\d{4}年)?(\d{1,2})月", q)
    if pair:
        check_remainder(pair)
        return months(year, int(pair[1]), year, int(pair[2]))

    quarter = re.findall(r"第?([一二三四\d])季度|[Qq](\d)", q)
    explicit = re.findall(r"(?<!\d)(\d{1,2})月", q)
    if len(quarter) + len(explicit) > 1:
        raise AmbiguousDate()
    if (quarter or explicit) and has_day_qualifier(q):
        raise AmbiguousDate()
    if quarter or re.search(r"本季度|这个季度|上个?季度", q):
        number = (MAX_DATE.month - 1) // 3 + 1
        if quarter:
            digit = "".join(quarter[0])
            number = "一二三四".index(digit) + 1 if digit in "一二三四" else int(digit)
        elif re.search("上个?季度", q):
            number -= 1
            if not number: year,number=year-1,4
        elif not quarter:
            return span(max(MIN_DATE,date(year,number*3-2,1)),MAX_DATE)
        return months(year, number * 3 - 2, year, number * 3)
    if explicit:
        month = int(explicit[0])
        return months(year, month, year, month)

    recent = re.search(r"(?:最近|过去|近)(\d+)天", q)
    if recent:
        n = int(recent[1])
        if not 1 <= n <= (MAX_DATE - MIN_DATE).days + 1:
            raise ValueError("outside snapshot")
        return span(MAX_DATE - (n - 1) * DAY, MAX_DATE)
    if has_day_qualifier(q) and re.search(_RELATIVE_MONTH, q):
        raise AmbiguousDate()
    if "上个月" in q or "上月" in q:
        end = MAX_DATE.replace(day=1) - DAY
        return span(end.replace(day=1), end)
    if re.search(r"本月|这个?月", q):
        return span(max(MIN_DATE,MAX_DATE.replace(day=1)), MAX_DATE)
    if "今天" in q or "昨天" in q:
        point = MAX_DATE - DAY if "昨天" in q else MAX_DATE
        return span(point, point)
    if "本周" in q or "上周" in q:
        if re.search(r"(?:本|上)周[一二三四五六日天末]", q):
            raise AmbiguousDate()
        monday = MAX_DATE - DAY * MAX_DATE.weekday()
        return span(monday - DAY * 7, monday - DAY) if "上周" in q else span(max(monday,MIN_DATE), MAX_DATE)
    if has_day_qualifier(q) or re.search(r"季度|[一二三四五六七八九十]+月|近\d+个?月", q):
        raise AmbiguousDate()
    if "全部日期" in q: return span(MIN_DATE,MAX_DATE)
    if years or re.search(r"今年|[上下]半年|全年|本年度",q):
        return span(max(MIN_DATE,date(year,7 if "下半年" in q else 1,1)),
                    min(MAX_DATE,date(year,6,30) if "上半年" in q else date(year,12,31)))
    return None
