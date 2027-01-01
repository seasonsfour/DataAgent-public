from datetime import timedelta
from decimal import Decimal
import pytest
from app.models import Session, RunResult
from app.language import prepare
from app.provider import resolve_plan
from app.planning import compare, explore, validate_task
from app.retrieval import search, passages
from app.semantic import SPEC, bounds, dataset_dates
from app import llm, models as db, planning, runs
from test_dialogue import analyst, conversation, follow
from test_listings import BASE, clients


def find(c, text):
    r = follow(c, text)
    assert r.status == "SUCCEEDED", (r.status, r.message)
    with Session() as s:
        return s.get(RunResult,r.id).result_json


@pytest.mark.parametrize("text,metric",[
    ("六月平均每单花了多少钱","aov"),("六月卖出几件","units"),("六月成交多少笔","paid_orders"),
    ("六月卖了多少钱","paid_gmv"),("六月退回了多少钱","refund_amount")])
def test_language(text,metric):
    assert resolve_plan(text).metric_ids == [metric]
    assert search(SPEC,text)[0]["id"] == metric


def test_reference(analyst):
    c = conversation(analyst)
    find(c,"六月华东卖了多少钱")
    find(c,"往前推一个月")
    r = find(c,"沿用上上轮，只看门店")
    assert r["date_range"]["start"]=="2026-06-01"
    assert {f["value"] for f in r["filters"]}=={"华东","门店"}
    assert find(c,"回到上上轮")["date_range"]["start"]=="2026-05-01"
    assert follow(conversation(analyst),"回到上上轮").status=="NEEDS_CLARIFICATION"


def test_period_compare(analyst):
    c = conversation(analyst)
    r = find(c,"对比五月和六月华东各渠道销售额")
    op = r["analysis"]
    assert op["mode"]=="compare" and len(op["steps"])==1
    base = op["steps"][0]
    assert base["date_range"]["start"]=="2026-05-01"
    assert base["filters"]==r["filters"] and base["filters"][0]["value"]=="华东"
    assert base["rows"] == find(c,"五月华东各渠道销售额")["rows"]
    assert len(op["rows"])==3
    for name,old,new,delta,rate in op["rows"]:
        assert Decimal(new)-Decimal(old)==Decimal(delta)
        assert rate.endswith("%")
    prior=find(c,"和上个月对比")["analysis"]["steps"][0]
    assert prior["date_range"]["start"]=="2026-04-01"
    assert prior["filters"]==base["filters"]


def test_adaptive(analyst):
    r = find(conversation(analyst),"深度分析六月销售额")
    op = r["analysis"]
    assert len(op["steps"]) == 2
    first,second = op["steps"]
    assert sum(Decimal(v) for _,v in first["rows"])==Decimal(r["rows"][0][0])
    top = max(first["rows"], key=lambda x: Decimal(x[1]))
    assert second["filters"][0]["value"] == top[0]
    assert sum(Decimal(v) for _,v in second["rows"])==Decimal(top[1])


def test_complete_task_after_clarification(analyst):
    c = conversation(analyst)
    assert follow(c,"对比五月和六月各渠道").status=="NEEDS_CLARIFICATION"
    r = find(c,"销售额")
    assert len(r["analysis"]["rows"]) == 3
    assert r["analysis"]["steps"][0]["date_range"]["start"] == "2026-05-01"
    c = conversation(analyst)
    assert follow(c,"深度分析销量").status=="NEEDS_CLARIFICATION"
    assert find(c,"六月")["analysis"]["mode"]=="explore"


def test_compare_cross_year():
    token=bounds.set(dataset_dates("2026-12-01","2027-01-31"))
    try:
        for text in ["2027年1月销售额比2026年12月增长多少","2027年1月销售额和上个月对比"]:
            ctx = dict(question=text)
            assert prepare(ctx) is None
            assert validate_task(resolve_plan(ctx["question"]),ctx["analysis"]).intent=="query"
            assert str(ctx["analysis"]["baseline"]["start"])=="2026-12-01"
    finally:
        bounds.reset(token)


def test_repair():
    seen, notes = [], []
    def fetch(title,dimensions,filters):
        seen.extend(dimensions)
        rows = [["华东",8]] if len(seen)==1 else [["门店",4],["线上",6]]
        return {"rows":rows,"truncated":False}
    explore(resolve_plan("六月订单数"), {"rows":[[10]]}, fetch, notes)
    assert seen==["region","channel"] and "跳过" in notes[0] and "线上" in notes[1]
    assert compare({"rows":[["A",1],["B",3]]},{"rows":[["A",0],["C",5]]})==[
        ["A",0,1,"1",None],["B",None,3,None,None],["C",5,None,None,None]]


@pytest.mark.parametrize("text",["深度分析六月客单价","对比4月和5月和6月销售额","对比六月和七月销量",
                                 "深度分析六月销售额的原因","对比5月和6月渠道销售额前两名","往前推一个月",
                                 "深度分析六月退款率","对比五月华东和六月华北销售额"])
def test_guard(text):
    ctx=dict(question=text,previous=None)
    p=prepare(ctx) or validate_task(resolve_plan(ctx["question"]),ctx.get("analysis"))
    assert p.intent!="query"


def test_document_evidence():
    doc = dict(title="核算手册",metric="paid_gmv",body="无关文字"*100+"\n\n"+"明细"*110+"实收核算采用已支付订单")
    spec = dict(SPEC,articles=[doc,dict(doc,title="售后",metric="refund_amount")])
    hits=passages(spec,"实收核算",metric_ids=["paid_gmv"])
    assert len(hits)==1 and hits[0]["paragraph"]==2 and "实收核算" in hits[0]["body"]
    assert len(hits[0]["body"])<=240 and "无关" not in hits[0]["body"]
    assert search(dict(SPEC,articles=[doc]),"实收核算")[0]["id"]=="paid_gmv"
    assert not passages(SPEC,"实收核算")


def test_model_review(deepseek_env):
    ctx=dict(question="六月华东销量",previous=None,pending=[],spec=SPEC)
    def respond(payload,ceiling):
        if len(payload["messages"])==2:
            return '{"intent":"query","limit":9999,"secret":"never-repeat-this"}'
        feedback=payload["messages"][-1]["content"]
        assert "limit" in feedback and "never-repeat-this" not in feedback
        return resolve_plan("五月各渠道销售额排名").model_dump_json()
    plan=llm.interpret_plan(None,None,ctx,benchmark_request=respond)
    # A syntactically repaired proposal can still conflict with the user's scope.
    assert plan.intent=="clarify" and "日期" in plan.clarification
    assert "2026-05-01" in plan.clarification and "2026-06-01" in plan.clarification
    assert ctx["corrections"]==["计划格式错误，已请求重试"]

    # An omission, unlike a contradictory value, can be filled from the request.
    repaired=llm.interpret_plan(None,None,ctx,benchmark_request=lambda *_: resolve_plan("六月销量").model_dump_json())
    assert repaired==resolve_plan("六月华东销量")
    assert "筛选" in ctx["corrections"][-1]


def test_resume_drill_down_and_share_only_main_query(clients, monkeypatch):
    owner, admin = clients
    doc = dict(title="核算手册",metric="units",body="销量按订单项统计")
    with db.Session.begin() as s:
        s.add(db.SemanticVersion(dataset_id="ds-a",version=1,spec=dict(SPEC,articles=[doc])))
        job = s.get(db.Run,"wait-01")
        job.question, job.created_at = "深度分析六月销量", db.now()

    calls = []
    execute = planning.execute
    def observe(candidate, plan, source):
        if calls == ["region"] and plan.dimensions == ["channel"]:
            calls.append("interrupted")
            raise runs.Stale()
        calls.extend(plan.dimensions)
        return execute(candidate, plan, source)

    monkeypatch.setattr(planning,"execute",observe)
    runs.process("wait-01")
    with db.Session.begin() as s:
        assert "analysis_1" in s.get(db.GraphState,"wait-01").payload
        s.get(db.Run,"wait-01").lease_until=db.now()-timedelta(seconds=1)
    monkeypatch.setattr(runs,"dispatch",lambda _: None)
    monkeypatch.setattr(runs,"execute",lambda *args:pytest.fail("repeated main query"))
    runs.reconcile()
    runs.process("wait-01")
    assert calls[:3] == ["region","interrupted","channel"]
    assert calls[3:] in ([],["category"])
    result = owner.get(BASE+"/runs/wait-01/result").json()
    steps = result["analysis"]["steps"]
    assert [s["columns"][0]["key"] for s in steps]==[axis for axis in calls if axis!="interrupted"]
    assert result["references"][0]["title"]=="核算手册"
    path = BASE+"/reports/wait-01"
    assert owner.put(path,json={"title":"销量"}).status_code==200
    share = owner.put(path+"/share",json={"enabled":True}).json()["share_id"]
    shared = admin.get(BASE+"/shared/"+share).json()["result"]
    assert shared["rows"]==result["rows"]
    assert not {"analysis","references","corrections","query"} & shared.keys()
