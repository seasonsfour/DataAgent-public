import csv
import io
from datetime import timedelta
import pytest
from fastapi.testclient import TestClient
from app import main,models as db
from app.security import COOKIE,new_session
from app.semantic import SPEC
from app.provider import expand_aliases, resolve_plan
from test_listings import clients,BASE


def test_report_permissions_revocation_and_csv(clients):
    owner,admin=clients
    path=BASE+"/reports/alpha-01"
    download=BASE+"/runs/alpha-01/result.csv"
    with db.Session.begin() as s:
        s.add(db.RunResult(run_id="alpha-01",result_json={
            "rows":[["  =X()",1],["\t+ABC",0],["换行\n文字",None]],
            "columns":[dict(label="分组"),dict(label="金额",unit="CNY")],
            "truncated":False,"query":{"sql":"private-sql"},"trace_id":"private-trace"}))
    assert admin.get(download).status_code==404
    assert admin.put(path,json={"title":"abc"}).status_code==404
    assert owner.put(path,json={"title":"测试"}).status_code==200
    assert owner.put(path,json={"title":"更新"}).status_code==200
    assert [row["title"] for row in owner.get(BASE+"/reports").json()]==["更新"]
    assert not admin.get(BASE+"/reports").json()
    response=owner.get(download)
    assert response.status_code==200
    rows=list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert rows==[["分组","金额 (CNY)"],["'  =X()","1"],["'\t+ABC","0"],["换行\n文字",""]]
    assert owner.put(path+"/share",json={"enabled":True},headers={"X-CSRF-Token":"bad"}).status_code==403
    link=BASE+"/shared/"+owner.put(path+"/share",json={"enabled":True}).json()["share_id"]
    assert TestClient(main.app).get(link).status_code==401
    with db.Session.begin() as s:
        token,_=new_session(s,s.get(db.User,"other"))
    with TestClient(main.app) as other:
        other.cookies.set(COOKIE,token)
        assert other.get(link).status_code==404
        assert other.get(link.replace("/workspaces/a/","/workspaces/b/")).status_code==404
    view=admin.get(link)
    assert view.status_code==200 and "private" not in view.text and "query" not in view.json()["result"]
    assert admin.delete(path).status_code==404
    assert owner.put(path+"/share",json={"enabled":False}).status_code==200
    assert admin.get(link).status_code==404
    link2=BASE+"/shared/"+owner.put(path+"/share",json={"enabled":True}).json()["share_id"]
    assert link2!=link
    assert owner.delete(BASE+"/conversations/old").status_code==200
    assert admin.get(link2).status_code==404 and owner.get(download).status_code==404
    assert not owner.get(BASE+"/reports").json()


def test_dictionary_acl_publish_and_restore(clients):
    owner,admin=clients
    path=BASE+"/admin/datasets/ds-a/versions"
    semantic=BASE+"/datasets/ds-a/semantic"
    with db.Session.begin() as s:
        s.add(db.SemanticVersion(dataset_id="ds-a",version=1,spec=SPEC))
        s.get(db.Run,"wait-01").status="CANCELLED"
    body=dict(base_version=1,metric="paid_gmv",aliases=["实收款项"],note="核对收款日报",view_note="明细粒度")
    assert owner.post(path,json=body).status_code==403
    assert admin.post(path.replace("ds-a","ds-b"),json=body).status_code==404
    assert admin.post(path,json={**body,"aliases":["订单数"]}).status_code==422
    assert admin.post(path,json={**body,"formula":"user-defined"}).status_code==422
    assert admin.post(path,json=body).json()=={"version":2}
    assert admin.post(path,json=body).status_code==409
    spec=owner.get(semantic).json()
    assert [m["id"] for m in spec["metrics"] if not m.get("view_note")]==["refund_amount"]
    assert resolve_plan(expand_aliases("六月实收款项",spec)).metric_ids==["paid_gmv"]
    search=BASE+"/datasets/ds-a/search"
    assert owner.get(search.replace("ds-a","ds-b"),params={"q":"GMV"}).status_code==404
    result=owner.get(search,params={"q":"实收款项"}).json()
    assert result["version"]==2 and result["items"][0]["id"]=="paid_gmv"
    assert owner.get(search,params={"q":"收款日报"}).json()["items"][0]["note"]=="核对收款日报"
    assert admin.post(path,json=dict(base_version=2,restore_version=1)).json()=={"version":3}
    assert admin.get(path).json()==[3,2,1]
    assert expand_aliases("六月实收款项",owner.get(semantic).json())=="六月实收款项"
    assert owner.get(search,params={"q":"实收款项"}).json()=={"version":3,"items":[]}


def test_source_approval_scope_health_and_changed_binding(clients,monkeypatch):
    from app import config,sources
    from app.analytics import ReaderUnavailable
    owner,admin=clients
    path=BASE+"/admin/sources"
    approval=dict(decision="approved")
    monkeypatch.setitem(config.SOURCES,"ext_trial","postgresql://example.invalid/db")
    monkeypatch.setitem(config.SOURCE_BINDINGS,"ext_trial","a")
    with db.Session.begin() as s:
        s.get(db.Dataset,"disabled").source_key="ext_trial"
        s.add(db.SourceCheck(dataset_id="disabled",binding=sources.binding("ext_trial"),
                             decision="pending",healthy=False))
    assert owner.get(path).status_code==403
    assert owner.patch(path+"/disabled",json=approval).status_code==403
    assert admin.patch(path+"/ds-a",json=approval).status_code==404
    assert admin.patch(path+"/ds-b",json=approval).status_code==404
    assert admin.patch(path+"/disabled",json=approval).status_code==409
    data=admin.get(path).text
    assert "ext_trial" not in data and "binding" not in data and "ds-b" not in data
    with db.Session.begin() as s:
        status=s.get(db.SourceCheck,"disabled")
        status.healthy=True
        status.checked_at=db.now()-timedelta(hours=25)
    assert admin.patch(path+"/disabled",json=approval).status_code==409
    with db.Session.begin() as s:
        s.get(db.SourceCheck,"disabled").checked_at=db.now()
    assert admin.patch(path+"/disabled",json=approval).json()["enabled"]
    with db.Session.begin() as s,monkeypatch.context() as patch:
        patch.setattr(config,"LOCAL",False)
        ds=s.get(db.Dataset,"disabled")
        sources.ensure_binding(s,ds)
        patch.setitem(config.SOURCES,"ext_trial","postgresql://other.invalid/db")
        with pytest.raises(ReaderUnavailable):
            sources.ensure_binding(s,ds)
    assert not admin.patch(path+"/disabled",json={"decision":"rejected"}).json()["enabled"]


def test_report_comparison_ownership_and_matching_grain(clients):
    owner,admin=clients
    path=BASE+"/reports/beta-01/compare/alpha-01"
    with db.Session.begin() as s:
        for rid,metric,rows in [
            ("alpha-01","paid_gmv",[["华东","42.20"],["西南","7.00"]]),
            ("beta-01","refund_amount",[["华东","0.00"],["华北","2.00"]]),
        ]:
            msg=s.query(db.Message).filter_by(run_id=rid,role="assistant").one()
            msg.confirmed_plan=dict(limit=200,metric_ids=[metric],dimensions=["region"])
            s.add(db.SavedReport(run_id=rid,title=metric))
            s.add(db.RunResult(run_id=rid,result_json=dict(rows=rows,truncated=False,date_range={"start":"2026-06-01",
                    "end_exclusive":"2026-07-01"},snapshot_id="demo",semantic_version=1,filters=[])))
    assert admin.get(path).status_code==404
    assert owner.get(path).json()["rows"]==[["华东","42.20","0.00"],["华北",None,"2.00"],["西南","7.00",None]]
    assert owner.get(path.replace("alpha-01","beta-01")).status_code==422
    for update in ({"truncated":True},{"filters":[{"field":"channel"}]},{"semantic_version":2},
                   {"snapshot_id":"v2"},{"date_range":{"start":"2026-01-01"}}):
        with db.Session.begin() as s:
            r=s.get(db.RunResult,"beta-01")
            r.result_json={**s.get(db.RunResult,"alpha-01").result_json,**update}
        assert owner.get(path).status_code==422
    owner.delete(BASE+"/reports/beta-01")
    assert owner.get(path).status_code==404
