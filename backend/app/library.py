"""Owned report snapshots, explicitly shared workspace views and dictionary revisions."""
import csv
import io
import re
from copy import deepcopy
from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .models import (Conversation, Dataset, Membership, Message, Run, RunResult, SavedReport,
                     SemanticVersion, User, uid, write_session)
from .operations import audit
from .provider import EXTRA_METRICS, restriction
from .runs import ACTIVE
from .scope import dataset, run
from .security import error, member, identify, require_csrf
from .semantic import METRICS, FILTER_VALUES, DIMENSIONS

router = APIRouter()


@router.get("/datasets/{did}/search")
def dictionary_search(wid:str,did:str,request:Request,q:str=Query(min_length=1,max_length=120)):
    from . import models
    from .retrieval import search,passages
    with models.Session() as s:
        actor,_=identify(request,s)
        member(s,actor,wid)
        d=dataset(s,wid,did)
        spec=s.get(SemanticVersion,(did,d.semantic_version)).spec
        data={"version":d.semantic_version,"items":search(spec,q)}
        if spec.get("articles"): data["articles"]=passages(spec,q)
        return data


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Save(Input):
    title: str = Field(min_length=1,max_length=100)


class Share(Input):
    enabled: bool = Field(strict=True)


def report_meta(row):
    return dict(run_id=row.run_id,title=row.title,created_at=row.created_at,share_id=row.share_id)


def saved_result(s, actor, wid, rid, lock=False):
    job = run(s,actor,wid,rid,lock)
    result = s.get(RunResult,job.id)
    if job.status!="SUCCEEDED" or not result:
        error(409,"RESULT_UNAVAILABLE","当前任务没有可用结果")
    return result.result_json


def csv_cell(value):
    if value is None:
        return ""
    if isinstance(value,str) and (value.startswith(("\t","\n","\r")) or
            value.lstrip(" \t\r\n\ufeff").startswith(("=","+","-","@","＝","＋","－","＠"))):
        return "'"+value
    return value


@router.get("/runs/{rid}/result.csv")
def export(wid:str,rid:str,request:Request):
    with write_session() as s:
        actor,_=identify(request,s)
        data=saved_result(s,actor,wid,rid)
        buf=io.StringIO(newline="")
        writer=csv.writer(buf,quoting=csv.QUOTE_ALL)
        writer.writerow([csv_cell(c["label"]+(" ("+c["unit"]+")" if c.get("unit") else "")) for c in data["columns"]])
        writer.writerows([csv_cell(v) for v in row] for row in data["rows"])
        audit(s,actor.id,wid,"report.export",rid,request.state.trace_id)
        s.commit()
    suffix="-partial" if data["truncated"] else ""
    return Response(buf.getvalue().encode("utf-8-sig"),media_type="text/csv",
                    headers={"Content-Disposition":f'attachment; filename="dataagent-{rid}{suffix}.csv"'})


@router.get("/reports")
def reports(wid:str,request:Request,offset:int=Query(0,ge=0),limit:int=Query(30,ge=1,le=100)):
    from . import models
    with models.Session() as s:
        actor,_=identify(request,s)
        member(s,actor,wid)
        stmt=(select(SavedReport,Run.conversation_id,Run.dataset_id)
              .join(Run,Run.id==SavedReport.run_id).join(Conversation,Conversation.id==Run.conversation_id)
              .join(Dataset,Dataset.id==Run.dataset_id)
              .where(Run.user_id==actor.id,Run.workspace_id==wid,Run.status=="SUCCEEDED",
                     Conversation.user_id==actor.id,Conversation.workspace_id==wid,Conversation.deleted.is_(False),
                     Dataset.enabled.is_(True),Dataset.workspace_id==wid,Conversation.dataset_id==Run.dataset_id)
              .order_by(SavedReport.created_at.desc(),SavedReport.run_id).offset(offset).limit(limit))
        return [dict(**report_meta(r),conversation_id=cid,dataset_id=did) for r,cid,did in s.execute(stmt)]


@router.put("/reports/{rid}")
def save(wid:str,rid:str,body:Save,request:Request):
    with write_session() as s:
        actor,_=require_csrf(request,s)
        saved_result(s,actor,wid,rid,True)
        row=s.get(SavedReport,rid)
        if not row:
            row=SavedReport(run_id=rid)
            s.add(row)
        row.title=body.title
        audit(s,actor.id,wid,"report.save",rid,request.state.trace_id)
        s.commit()
        return report_meta(row)


def comparable(s, actor, wid, rid):
    data=saved_result(s,actor,wid,rid)
    report=s.get(SavedReport,rid)
    if not report:
        error(404,"NOT_FOUND","报告不存在")
    plan=s.scalar(select(Message.confirmed_plan).where(Message.run_id==rid,Message.role=="assistant"))
    if (not plan or data["truncated"] or plan.get("position") or plan.get("per_group")
            or plan.get("limit")!=200 or plan.get("comparison")
            or plan["metric_ids"] not in (["paid_gmv"],["refund_amount"])):
        error(422,"INCOMPATIBLE_REPORT","请分别收藏一份完整的销售额报告和一份完成退款额报告，不使用排名或占比。")
    dims=plan["dimensions"]
    rows={tuple(row[:-1]):row[-1] for row in data["rows"]}
    if len(rows)!=len(data["rows"]) or any(len(key)!=len(dims) for key in rows):
        error(422,"INCOMPATIBLE_REPORT","报告的分组不唯一或不完整。")
    scope=(s.get(Run,rid).dataset_id,data["snapshot_id"],data["semantic_version"],
           data["date_range"],dims,data["filters"])
    return scope,plan["metric_ids"][0],rows


@router.get("/reports/{rid}/compare/{other}")
def compare(wid:str,rid:str,other:str,request:Request):
    """Align already-aggregated snapshots. Never join raw facts or impute missing amounts."""
    with write_session() as s:
        actor,_=identify(request,s)
        scope,m1,first=comparable(s,actor,wid,rid)
        second_scope,m2,second=comparable(s,actor,wid,other)
        if m1==m2 or scope!=second_scope:
            error(422,"INCOMPATIBLE_REPORT","请选择同数据集、快照、版本、日期、分组和筛选条件的销售额与完成退款额。")
        sales,refunds=(first,second) if m1=="paid_gmv" else (second,first)
        rows=[[*k,sales.get(k),refunds.get(k)] for k in sorted(sales.keys()|refunds.keys(),key=str)]
        if len(rows)>200:
            error(422,"TOO_MANY_GROUPS","合并后超过 200 组，请缩小查询范围。")
        audit(s,actor.id,wid,"report.compare",rid,request.state.trace_id)
        s.commit()
        return {"rows":rows,"date_range":scope[3],"snapshot_id":scope[1],"semantic_version":scope[2],
                "dimensions":[DIMENSIONS[d] for d in scope[4]]}


@router.delete("/reports/{rid}")
def remove(wid:str,rid:str,request:Request):
    with write_session() as s:
        actor,_=require_csrf(request,s)
        run(s,actor,wid,rid,True)
        row=s.get(SavedReport,rid)
        if row:
            s.delete(row)
            audit(s,actor.id,wid,"report.remove",rid,request.state.trace_id)
        s.commit()
        return {"ok":True}


@router.put("/reports/{rid}/share")
def share(wid:str,rid:str,body:Share,request:Request):
    with write_session() as s:
        actor,_=require_csrf(request,s)
        saved_result(s,actor,wid,rid,True)
        row=s.get(SavedReport,rid)
        if not row:
            error(404,"NOT_FOUND","报告不存在")
        row.share_id=(row.share_id or uid()) if body.enabled else None
        audit(s,actor.id,wid,"report.share" if body.enabled else "report.revoke",rid,request.state.trace_id)
        s.commit()
        return report_meta(row)


@router.get("/shared/{key}")
def shared(wid:str,key:str,request:Request):
    with write_session() as s:
        actor,_=identify(request,s)
        member(s,actor,wid)
        stmt=(select(SavedReport,Run,RunResult).join(Run,Run.id==SavedReport.run_id)
              .join(RunResult,RunResult.run_id==Run.id).join(Conversation,Conversation.id==Run.conversation_id)
              .join(User,User.id==Run.user_id)
              .where(SavedReport.share_id==key,Run.workspace_id==wid,Run.status=="SUCCEEDED",User.enabled.is_(True),
                     Conversation.deleted.is_(False),Conversation.workspace_id==wid,Conversation.user_id==Run.user_id,
                     Conversation.dataset_id==Run.dataset_id))
        item=s.execute(stmt).first()
        if not item or not s.get(Membership,(wid,item[1].user_id)):
            error(404,"NOT_FOUND","报告不存在或已取消分享")
        report,job,result=item
        dataset(s,wid,job.dataset_id)
        visible=("rows","columns","row_count","scope","date_range","summary","chart","truncated",
                 "snapshot_id","semantic_version","metrics")
        audit(s,actor.id,wid,"report.view",job.id,request.state.trace_id)
        s.commit()
        return {"title":report.title,"result":{k:result.result_json[k] for k in visible if k in result.result_json}}


class Revision(Input):
    base_version: int = Field(ge=1)
    metric: str = Field(max_length=50)
    aliases: list[str] = Field(max_length=8)
    note: str = Field(max_length=300)
    view_note: str | None = Field(default=None,max_length=600)


class Article(Input):
    base_version: int=Field(ge=1)
    metric: str=Field(max_length=50)
    title: str=Field(min_length=1,max_length=60)
    body: str=Field(max_length=3000)
    remove: bool=Field(default=False,strict=True)


class Rollback(Input):
    base_version: int = Field(ge=1)
    restore_version: int = Field(ge=1)


@router.get("/admin/datasets/{did}/versions")
def versions(wid:str,did:str,request:Request):
    from . import models
    with models.Session() as s:
        actor,_=identify(request,s)
        member(s,actor,wid,True)
        dataset(s,wid,did)
        return list(s.scalars(select(SemanticVersion.version).where(SemanticVersion.dataset_id==did)
                              .order_by(SemanticVersion.version.desc())))


def revise(spec, body):
    metric=next((m for m in spec["metrics"] if m["id"]==body.metric),None)
    if not metric or body.metric not in METRICS:
        error(422,"INVALID_METRIC","请选择现有指标")
    protected=[v for values in FILTER_VALUES.values() for v in values]
    protected += [a for m in spec["metrics"] for a in METRICS[m["id"]]["aliases"]+list(EXTRA_METRICS.get(m["id"],()))+
                  (m.get("custom_aliases",[]) if m["id"]!=body.metric else [])]
    for word in body.aliases:
        if (not re.fullmatch(r"[\u4e00-\u9fffA-Za-z]{2,16}",word) or restriction(word)
                or re.search("日期|地区|渠道|品类|季度|最近|前|后|排名|按月|趋势|忽略|指令|不看|排除",word)
                or any(a.lower() in word.lower() or word.lower() in a.lower() for a in protected)):
            error(422,"INVALID_ALIAS","别名应为 2 至 16 个汉字或字母，不能重复或与已有业务词冲突")
        protected.append(word)
    metric.update(custom_aliases=body.aliases,aliases=METRICS[body.metric]["aliases"]+body.aliases,note=body.note)
    if body.view_note is not None:
        for item in spec["metrics"]:
            if METRICS[item["id"]]["view"]==METRICS[body.metric]["view"]:
                item["view_note"]=body.view_note


@router.post("/admin/datasets/{did}/versions",status_code=201)
def publish(wid:str,did:str,body:Revision|Rollback|Article,request:Request):
    with write_session() as s:
        actor,_=require_csrf(request,s)
        member(s,actor,wid,True)
        d=s.scalar(select(Dataset).where(Dataset.id==did,Dataset.workspace_id==wid,
                                         Dataset.enabled.is_(True)).with_for_update())
        if not d:
            error(404,"NOT_FOUND","数据集不存在")
        if d.semantic_version!=body.base_version:
            error(409,"STALE_VERSION","词典已更新，请刷新后重新编辑")
        if s.scalar(select(Run.id).where(Run.dataset_id==did,Run.status.in_(ACTIVE)).limit(1)):
            error(409,"ACTIVE_RUN","数据集有进行中的任务，请稍后发布")
        restore=isinstance(body,Rollback)
        original=s.get(SemanticVersion,(did,body.restore_version if restore else body.base_version))
        if not original:
            error(404,"NOT_FOUND","原版本不存在")
        spec=deepcopy(original.spec)
        if isinstance(body,Article):
            if body.metric not in METRICS: error(422,"INVALID_METRIC","指标不存在")
            docs=[x for x in spec.get("articles",[]) if x["title"]!=body.title]
            if not body.remove:
                if not body.body or len(docs)>=30: error(422,"LIMIT","正文不能为空，最多 30 篇文档")
                docs.append(body.model_dump(include={"title","body","metric"}))
            spec["articles"]=docs
        elif not restore:
            revise(spec,body)
        d.semantic_version+=1
        s.add(SemanticVersion(dataset_id=did,version=d.semantic_version,spec=spec))
        audit(s,actor.id,wid,"dictionary.restore" if restore else "dictionary.publish",did,request.state.trace_id,
              code=f"v{d.semantic_version}")
        s.commit()
        return {"version":d.semantic_version}

@router.get("/admin/sources")
def sources(wid:str,request:Request):
    from . import models
    from .models import SourceCheck
    with models.Session() as s:
        actor,_=identify(request,s)
        member(s,actor,wid,True)
        rows=s.execute(select(Dataset,SourceCheck).outerjoin(SourceCheck,Dataset.id==SourceCheck.dataset_id)
                       .where(Dataset.workspace_id==wid).order_by(Dataset.name))
        return [dict(id=d.id,name=d.name,snapshot_id=d.snapshot_id,enabled=d.enabled,
                     checked_at=check.checked_at if check else None,
                     healthy=check.healthy if check else None,
                     decision=check.decision if check else "preset",managed=d.source_key.startswith("ext_"))
                for d,check in rows]


class Decision(Input):
    decision: str = Field(pattern="^(approved|rejected)$")


@router.patch("/admin/sources/{did}")
def decide(wid:str,did:str,body:Decision,request:Request):
    from datetime import timedelta
    from .models import SourceCheck, now
    with write_session() as s:
        actor,_=require_csrf(request,s)
        member(s,actor,wid,True)
        ds=s.scalar(select(Dataset).where(Dataset.workspace_id==wid,Dataset.id==did).with_for_update())
        if not ds or not ds.source_key.startswith("ext_"):
            error(404,"NOT_FOUND","待审批数据源不存在")
        check=s.get(SourceCheck,did)
        if not check or (body.decision=="approved" and (not check.healthy or not check.binding
                or check.checked_at<now()-timedelta(hours=24))):
            error(409,"CHECK_REQUIRED","请运维人员在 Worker 重新检查连接")
        ds.enabled=body.decision=="approved"
        check.decision=body.decision
        audit(s,actor.id,wid,"source."+body.decision,did,request.state.trace_id)
        s.commit()
        return {"decision":check.decision,"enabled":ds.enabled}
