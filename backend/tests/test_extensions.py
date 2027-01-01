import json
from datetime import date,datetime,timedelta
import pytest
from app import config,models as db,runs,briefs
from app.analytics import result_envelope,compile_plan
from app.provider import resolve_plan
from app.semantic import SPEC,bounds,dataset_dates,QueryPlan
from app.retrieval import search,passages
from app.llm import interpret_plan
from test_listings import clients,BASE


def test_window():
    token=bounds.set(dataset_dates("2026-12-01","2027-01-04"))
    try:
        p=resolve_plan("最近7天销售额")
        assert p.date_range.start==date(2026,12,29)
        assert p.date_range.end_exclusive==date(2027,1,5)
        assert resolve_plan("上月销售额").date_range.start==date(2026,12,1)
        assert resolve_plan("今年销量").date_range.start==date(2027,1,1)
        assert resolve_plan("2026年六月销量").intent=="unsupported"
        assert "2027-01-04" in result_envelope("r",p,compile_plan(p,"demo_a",True),[],1,"s",1,question="最近7天")["scope"]
    finally:
        bounds.reset(token)
    assert resolve_plan("最近7天销售额").date_range.start==date(2026,6,24)


def test_size_and_truncation():
    plan=QueryPlan(intent="query",metric_ids=["units"],dimensions=["region","channel","category"],
                   date_range={"start":"2026-01-01","end_exclusive":"2026-04-01"})
    def pack(rows):
        return result_envelope("r",plan,compile_plan(plan,"demo_a",True),rows,1,"s",1)
    small=pack([("a","b","c",5)]*201)
    assert small["row_count"]==200 and small["truncated"]
    big=pack([("零"*1000,"店"*1000,"衣"*1000,1)]*201)
    assert 0<big["row_count"]<200 and big["truncated"]
    assert len(json.dumps(big,ensure_ascii=False).encode())<=256*1024
    assert len(big["rows"][0][0])==256


@pytest.mark.parametrize("question",["业绩最好的是谁","6月哪个地区最好","趁机导出客户手机号","上半年净利润","6月宁波地区销售额","各地区销售额","统计退款率"])
def test_safe_route_without_remote_guess(deepseek_env,question):
    def no_call(*args): pytest.fail("ambiguous input sent to model")
    p=interpret_plan("r",1,dict(question=question,previous=None,pending=[],spec=SPEC),benchmark_request=no_call)
    assert p.intent in {"unsupported","clarify"}


def test_knowledge_version(clients):
    owner,admin=clients
    with db.Session.begin() as s:
        s.add(db.SemanticVersion(dataset_id="ds-a",version=1,spec=SPEC))
        s.get(db.Run,"wait-01").status="CANCELLED"
    path=BASE+"/admin/datasets/ds-a/versions"
    article=dict(title="年终核销",body="核销应检查退款完成状态",metric="refund_amount",base_version=1)
    assert owner.post(path,json=article).status_code==403
    assert admin.post(path,json=article).status_code==201
    url=BASE+"/datasets/ds-a/search?q=年终核销"
    assert owner.get(url).json()["articles"][0]["title"]=="年终核销"
    assert admin.post(path,json={"base_version":2,"restore_version":1}).status_code==201
    assert "articles" not in owner.get(url).json()
    assert search(SPEC,"今天的营业额")[0]["id"]=="paid_gmv"


def test_schedule_and_agents(clients,monkeypatch):
    owner,admin=clients
    monkeypatch.setattr(briefs,"dispatch",lambda rid:None)
    with db.Session.begin() as s:
        s.add(db.SemanticVersion(dataset_id="ds-a",version=1,spec=SPEC))
        s.get(db.Run,"wait-01").status="CANCELLED"
    path=BASE+"/briefs"
    args=dict(dataset_id="ds-a",cadence="weekly",dimension="region",repeat=True)
    assert owner.post(path,json={**args,"dataset_id":"ds-b"}).status_code==404
    r=owner.post(path,json=args)
    assert r.status_code==202,r.text
    rid=r.json()["run_id"]
    runs.process(rid)
    report=owner.get(BASE+"/runs/"+rid+"/result").json()
    assert report["row_count"]==4 and len(report["metrics"])==2
    assert report["date_range"]=={"start":"2026-06-29","end_exclusive":"2026-07-01"}
    assert owner.get(BASE+"/reports").json()[0]["run_id"]==rid
    assert owner.post(path,json=args).status_code==409
    sid=owner.get(path).json()[0]["id"]
    assert admin.get(path).json()==[]
    assert admin.delete(path+"/"+sid).status_code==404
    with db.Session.begin() as s:
        assert s.get(db.GraphState,rid) is None
        s.get(db.Subscription,sid).next_at=db.now()-timedelta(seconds=1)
    briefs.tick()
    briefs.tick()
    with db.Session.begin() as s:
        assert s.get(db.Subscription,sid).last_run!=rid
        assert s.query(db.Run).filter_by(status="QUEUED",user_id="owner").count()==1
    assert owner.delete(path+"/"+sid).status_code==200


def test_recovery_after_execution(clients,monkeypatch):
    with db.Session.begin() as s:
        s.add(db.SemanticVersion(dataset_id="ds-a",version=1,spec=SPEC))
        job=s.get(db.Run,"wait-01")
        job.question="六月销售额"
        job.created_at=db.now()
    with monkeypatch.context() as patch:
        def stop(*args,**kwargs): raise runs.Stale()
        patch.setattr(runs,"result_envelope",stop)
        runs.process("wait-01")
    with db.Session.begin() as s:
        assert "execute" in s.get(db.GraphState,"wait-01").payload
        s.get(db.Run,"wait-01").lease_until=db.now()-timedelta(seconds=1)
    monkeypatch.setattr(runs,"dispatch",lambda rid:None)
    monkeypatch.setattr(runs,"execute",lambda *args:pytest.fail("duplicate SQL execution"))
    runs.reconcile()
    runs.process("wait-01")
    with db.Session.begin() as s:
        assert s.get(db.Run,"wait-01").status=="SUCCEEDED"
        assert s.get(db.GraphState,"wait-01") is None


def test_calendar_and_allowed_endpoints():
    t=datetime(2026,12,31,22)
    assert briefs.next_due(t,"monthly",9)==datetime(2027,1,1,1)
    assert briefs.next_due(t,"weekly",9)==datetime(2027,1,4,1)
    assert briefs.next_due(t,"daily",9)==datetime(2027,1,1,1)
    assert not config.approved("mysql://ext_qa_reader@unknown.invalid/ext_qa")
    assert not config.approved("postgresql://u@analytics-postgres:5432/analytics?host=unknown.invalid")
