from datetime import date, timedelta
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

METRICS = {
 "paid_gmv": {"label":"已支付订单销售额","unit":"CNY","formula":"SUM(line_amount)","view":"v_paid_order_items","aliases":["销售额","成交额","GMV","销售金额"],"definition":"已支付且未取消订单项数量 × 成交单价，未扣除退款"},
 "paid_orders":{"label":"已支付订单数","unit":"单","formula":"COUNT(DISTINCT order_id)","view":"v_paid_order_items","aliases":["订单数","订单量","订单数量"],"definition":"已支付且未取消的不同订单 ID 数量"},
 "units":{"label":"销售件数","unit":"件","formula":"SUM(quantity)","view":"v_paid_order_items","aliases":["销售件数","销量","件数"],"definition":"已支付订单项商品数量之和"},
 "aov":{"label":"客单价","unit":"CNY/单","formula":"SUM(line_amount) / NULLIF(COUNT(DISTINCT order_id), 0)","view":"v_paid_order_items","aliases":["客单价"],"definition":"已支付销售额除以不同订单数，分母为零时为 NULL"},
 "refund_amount":{"label":"完成退款额","unit":"CNY","formula":"SUM(refund_amount)","view":"v_completed_refunds","aliases":["退款额","退款金额","退款"],"definition":"已完成退款记录金额之和，按退款完成日期统计"},
}
DIMENSIONS = {"day":"日","week":"周","month":"月","category":"商品类别","channel":"渠道","region":"地区"}
FILTER_VALUES = {"region":["华东","华北","华南","西南"],"channel":["线上","门店","经销"],"category":["数码","家居","服饰","食品","运动"]}
MIN_DATE, MAX_DATE = date(2026,1,1), date(2026,6,30)
from contextvars import ContextVar
bounds = ContextVar("dataset_bounds", default=(MIN_DATE, MAX_DATE))

def dataset_dates(start,end):
    lo,hi=date.fromisoformat(start),date.fromisoformat(end)
    if lo>hi or not 1901<=lo.year<=hi.year<=9998:
        raise ValueError("invalid dataset period")
    return lo,hi

SPEC = {"metrics":[{"id":k,**{x:y for x,y in v.items() if x!="formula" and x!="view"}} for k,v in METRICS.items()],
 "dimensions":DIMENSIONS,"filter_values":FILTER_VALUES,"timezone":"Asia/Shanghai",
 "examples":["2026年6月各渠道销售额排名","2026年4月每周销售额趋势","最近7天订单数","2026年6月华东地区客单价"]}
Metric = Literal["paid_gmv","paid_orders","units","aov","refund_amount"]
Dimension = Literal["day","week","month","category","channel","region"]
class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")
class DateRange(Strict):
    start: date
    end_exclusive: date
class Filter(Strict):
    field: Literal["region","channel","category"]
    op: Literal["eq","in"]
    value: str | list[str]
    @model_validator(mode="after")
    def check(self):
        vals = [self.value] if isinstance(self.value,str) else self.value
        if self.op=="eq" and not isinstance(self.value,str): raise ValueError("eq requires one value")
        if self.op=="in" and not isinstance(self.value,list): raise ValueError("in requires list")
        # Unknown business values may legitimately yield zero rows; no SQL interpolation.
        if not 1<=len(vals)<=10 or any(not v or len(v)>80 for v in vals):
            raise ValueError("invalid filter value")
        return self
class Order(Strict):
    field: Metric | Dimension
    direction: Literal["asc","desc"]
class QueryPlan(Strict):
    intent: Literal["query","clarify","unsupported"]
    metric_ids: list[Metric] = Field(default_factory=list,max_length=5)
    dimensions: list[Dimension] = Field(default_factory=list,max_length=3)
    date_range: DateRange | None = None
    filters: list[Filter] = Field(default_factory=list,max_length=3)
    order_by: list[Order] = Field(default_factory=list,max_length=5)
    limit: int = Field(default=200,ge=1,le=200,strict=True)
    position: int | None = Field(default=None, ge=1, le=200, strict=True)
    per_group: int | None = Field(default=None, ge=1, le=200, strict=True)
    comparison: Literal["difference","share"] | None = None
    clarification: str | None = Field(default=None,max_length=500)
    @model_validator(mode="after")
    def validate_plan(self):
        if any([self.position,self.per_group,self.comparison]) and self.intent!="query":
            raise ValueError("analysis requires query")
        if self.position and (self.limit!=1 or not self.order_by or not self.dimensions):
            raise ValueError("invalid position")
        if self.per_group and (len(self.dimensions)!=2 or not set(self.dimensions)<=set(FILTER_VALUES)
                               or not self.order_by or self.limit!=200 or self.position):
            raise ValueError("invalid per-group ranking")
        if self.comparison and (len(self.dimensions)!=1 or self.order_by or self.limit!=200):
            raise ValueError("invalid comparison")
        if self.intent!="query":
            if self.metric_ids or self.dimensions or self.date_range or self.filters or self.order_by:
                raise ValueError("non-query cannot contain an executable plan")
            return self
        if not self.metric_ids or not self.date_range: raise ValueError("metric and date required")
        lo,hi=bounds.get()
        if not (lo <=  self.date_range.start < self.date_range.end_exclusive <= hi+timedelta(days=1)):
            raise ValueError("date outside snapshot")
        if len(set(self.metric_ids))!=len(self.metric_ids) or len(set(self.dimensions))!=len(self.dimensions):
            raise ValueError("duplicate metric/dimension")
        views={METRICS[m]["view"] for m in self.metric_ids}
        if len(views)!=1: raise ValueError("mixed facts")
        if "v_completed_refunds" in views and ("category" in self.dimensions or any(f.field=="category" for f in self.filters)):
            raise ValueError("refund category unsupported")
        if any(o.field not in self.metric_ids+self.dimensions for o in self.order_by):
            raise ValueError("invalid sort")
        if len({f.field for f in self.filters})!=len(self.filters): raise ValueError("duplicate filters")
        return self

