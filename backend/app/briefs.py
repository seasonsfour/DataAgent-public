"""Workspace-private scheduled briefs. All clocks in storage are UTC."""
from datetime import timedelta
from typing import Literal
from fastapi import APIRouter,Request
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select,func
from . import models as db
from .security import identify,require_csrf,member,error
from .scope import dataset
from .operations import audit
from .runs import ACTIVE,emit,dispatch

router=APIRouter()
CST=timedelta(hours=8)
DAY=timedelta(days=1)
NAMES={"daily":"日报","weekly":"周报","monthly":"月报"}

class RequestBrief(BaseModel):
    model_config=ConfigDict(extra="forbid")
    dataset_id:str=Field(min_length=1,max_length=36)
    cadence:Literal["daily","weekly","monthly"]
    dimension:Literal["channel","region"]
    hour:int=Field(default=9,ge=0,le=23,strict=True)
    repeat:bool=Field(default=False,strict=True)


def next_due(now,cadence,hour):
    local=now+CST
    t=local.replace(hour=hour,minute=0,second=0,microsecond=0)
    if cadence=="monthly":
        t=t.replace(day=1)
        if t<=local: t=(t+31*DAY).replace(day=1)
    elif cadence=="weekly":
        t-=t.weekday()*DAY
        if t<=local: t+=7*DAY
    elif t<=local: t+=DAY
    return t-CST


def enqueue(s,d,sub,instant):
    actor=s.scalar(select(db.User).where(db.User.id==sub.owner).with_for_update())
    if not actor or not actor.enabled or not d.enabled or not s.get(db.Membership,(d.workspace_id,sub.owner)):
        return None
    stmt=select(func.count()).select_from(db.Run).where(db.Run.user_id==sub.owner)
    if s.scalar(stmt.where(db.Run.status.in_(ACTIVE)))>=2 or s.scalar(
            stmt.where(db.Run.created_at>=instant-timedelta(minutes=1)))>=10:
        return None
    label=NAMES[sub.cadence]+" · "+("渠道" if sub.dimension=="channel" else "地区")+"销售与退款 · "+d.date_max
    c=db.Conversation(workspace_id=d.workspace_id,dataset_id=d.id,user_id=actor.id,title=label)
    s.add(c)
    s.flush()
    job=db.Run(workspace_id=d.workspace_id,user_id=actor.id,dataset_id=d.id,conversation_id=c.id,
               snapshot_id=d.snapshot_id,semantic_version=d.semantic_version,question=label,
               status="QUEUED",idempotency_key=db.uid(),input_hash=db.uid())
    s.add(job)
    s.flush()
    s.add(db.Message(run_id=job.id,conversation_id=c.id,role="user",content=label))
    emit(s,job,"queued")
    s.add(db.GraphState(run_id=job.id,payload={"brief":{"cadence":sub.cadence,"dimension":sub.dimension}}))
    audit(s,actor.id,d.workspace_id,"brief.submit",job.id,job.trace_id)
    sub.last_run=job.id
    return job


@router.post("/briefs",status_code=202)
def create(wid:str,body:RequestBrief,request:Request):
    with db.write_session() as s:
        actor,_=require_csrf(request,s)
        member(s,actor,wid)
        d=dataset(s,wid,body.dataset_id)
        t=db.now()
        sub=db.Subscription(owner=actor.id,dataset_id=d.id,cadence=body.cadence,dimension=body.dimension,
                            hour=body.hour,next_at=next_due(t,body.cadence,body.hour))
        job=enqueue(s,d,sub,t)
        if not job: error(429,"RATE_LIMIT","任务过多，请稍后再试")
        if body.repeat:
            if s.scalar(select(db.Subscription.id).filter_by(owner=actor.id,dataset_id=d.id,
                    cadence=body.cadence,dimension=body.dimension)):
                error(409,"DUPLICATE","同一数据集和分组已有此周期的订阅")
            s.add(sub)
            s.flush()
            audit(s,actor.id,wid,"brief.subscribe",sub.id,job.trace_id)
        s.commit()
    try: dispatch(job.id)
    except Exception: pass  # Durable queue is redelivered by reconcile.
    return {"run_id":job.id,"conversation_id":job.conversation_id}


@router.get("/briefs")
def subscriptions(wid:str,request:Request):
    with db.Session() as s:
        actor,_=identify(request,s)
        member(s,actor,wid)
        stmt=select(db.Subscription,db.Dataset).join(db.Dataset).where(db.Subscription.owner==actor.id,
            db.Dataset.workspace_id==wid).order_by(db.Subscription.next_at)
        return [dict(id=row.id,name=d.name,cadence=row.cadence,dimension=row.dimension,
                     next_at=row.next_at.isoformat()+"Z",enabled=d.enabled) for row,d in s.execute(stmt)]


@router.delete("/briefs/{sid}")
def cancel(wid:str,sid:str,request:Request):
    with db.write_session() as s:
        actor,_=require_csrf(request,s)
        member(s,actor,wid)
        row=s.scalar(select(db.Subscription).join(db.Dataset).where(db.Subscription.id==sid,
                     db.Subscription.owner==actor.id,db.Dataset.workspace_id==wid).with_for_update())
        if not row: error(404,"NOT_FOUND","未找到订阅")
        s.delete(row)
        audit(s,actor.id,wid,"brief.unsubscribe",sid,request.state.trace_id)
        s.commit()
        return {"ok":True}


def tick():
    # Advance the trigger and durably insert the run in the same transaction.
    t=db.now()
    with db.write_session() as s:
        rows=s.scalars(select(db.Subscription).where(db.Subscription.next_at<=t)
               .order_by(db.Subscription.next_at).limit(50).with_for_update(skip_locked=True)).all()
        for sub in rows:
            d=s.get(db.Dataset,sub.dataset_id)
            if not d.enabled or not s.get(db.Membership,(d.workspace_id,sub.owner)) or not s.get(db.User,sub.owner).enabled:
                sub.next_at=next_due(t,sub.cadence,sub.hour)
            elif enqueue(s,d,sub,t):
                sub.next_at=next_due(t,sub.cadence,sub.hour)
            else:
                sub.next_at=t+timedelta(minutes=1)
        s.commit()
