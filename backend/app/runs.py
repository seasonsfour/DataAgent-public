"""Durable state machine. Application DB is authoritative, not the queue."""
import logging
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread
from time import monotonic, sleep
from sqlalchemy import select, delete
from . import config
from .models import *
from .semantic import bounds,dataset_dates,QueryPlan
import json
from .operations import log_event, run_event
from .llm import interpret_plan,ProviderUnavailable,BudgetExceeded
from .analytics import compile_plan,guard,execute,result_envelope,PolicyError,QueryError,QueryTimeout,ReaderUnavailable

ACTIVE={"QUEUED","RUNNING","CANCEL_REQUESTED"}
TERMINAL={"SUCCEEDED","FAILED","REJECTED","NEEDS_CLARIFICATION","CANCELLED"}
MODEL_ERRORS = {
    "SQL_TIMEOUT": "查询执行超过 5 秒，请缩小日期范围或减少分组。",
    "READER_UNAVAILABLE": "分析数据库暂时无法连接，请稍后重试或联系管理员。",
    "MODEL_AUTH": "模型服务认证失败，请联系管理员检查 API 密钥。",
    "MODEL_BALANCE": "模型服务账户余额不足，请联系管理员。",
    "MODEL_BUDGET": "已达到模型调用预算或次数限制。",
    "MODEL_RATE_LIMIT": "模型服务请求过于频繁，请稍后重试。",
    "MODEL_TIMEOUT": "模型服务响应超时，请稍后重试。",
    "MODEL_NETWORK": "无法连接模型服务，请检查网络后重试。",
    "MODEL_CONFIG": "模型配置不完整或不正确，请联系管理员。",
    "MODEL_INVALID_PLAN": "模型未能生成有效的查询计划，请换一种问法。",
    "MODEL_UNAVAILABLE": "模型服务暂时不可用，请稍后重试。",
}
pool=ThreadPoolExecutor(max_workers=2)
def emit(s,r,kind,**payload):
    r.seq+=1
    s.add(RunEvent(run_id=r.id,seq=r.seq,event_type=kind,payload={"run_id":r.id,"trace_id":r.trace_id or r.id,"status":r.status,"stage":r.stage,**payload}))
def finalize(s,r,status,message,code=None,result=None,plan=None):
    if r.status in TERMINAL: return
    r.status=status;r.stage="terminal";r.finished_at=now();r.message=message;r.error_code=code
    workflow=s.get(GraphState,r.id)
    if workflow:
        if status=="SUCCEEDED" and workflow.payload.get("brief"):
            s.add(SavedReport(run_id=r.id,title=r.question))
        s.delete(workflow)
    s.execute(delete(PlanCheckpoint).where(PlanCheckpoint.run_id==r.id))
    run_event(s,r,"run.terminal","alert" if code in ("SQL_POLICY","ACCESS_REVOKED") else status.lower(),code)
    if result is not None: s.add(RunResult(run_id=r.id,result_json=result))
    s.add(Message(conversation_id=r.conversation_id,run_id=r.id,role="assistant",content=message,confirmed_plan=plan))
    emit(s,r,"terminal",result_available=status=="SUCCEEDED",message=message)
def locked(s,rid):
    return s.scalar(select(Run).where(Run.id==rid).with_for_update().execution_options(populate_existing=True))
def authorized(s,r):
    c=s.get(Conversation,r.conversation_id);d=s.get(Dataset,r.dataset_id);u=s.get(User,r.user_id)
    return bool(u and u.enabled and s.get(Membership,(r.workspace_id,r.user_id)) and c and not c.deleted and c.workspace_id==r.workspace_id and c.user_id==r.user_id and c.dataset_id==r.dataset_id and d and d.enabled and d.workspace_id==r.workspace_id and d.snapshot_id==r.snapshot_id and d.semantic_version==r.semantic_version and s.get(SemanticVersion,(d.id,r.semantic_version)))
class Stale(Exception): pass
def current(s,rid,lease):
    r=locked(s,rid)
    if not r or r.lease_version!=lease or r.status not in ("RUNNING","CANCEL_REQUESTED"): raise Stale()
    if r.status=="CANCEL_REQUESTED": finalize(s,r,"CANCELLED","任务已取消。");s.commit();raise Stale()
    if not r.lease_until or r.lease_until<=now():
        raise Stale()
    if not r.deadline_at or r.deadline_at<=now():
        finalize(s,r,"FAILED","任务执行超时。","RUN_TIMEOUT");s.commit();raise Stale()
    if not authorized(s,r):
        finalize(s,r,"REJECTED","当前任务已失去访问权限。","ACCESS_REVOKED");s.commit();raise Stale()
    return r
def stage(rid,lease,name,fn):
    with write_session() as s:
        r=current(s,rid,lease);r.stage=name;emit(s,r,"stage");s.commit()
    t=monotonic();status="ok"
    try: return fn()
    except Exception: status="error";raise
    finally:
        with write_session() as s:
            r=locked(s,rid)
            if r and r.lease_version==lease and r.status=="RUNNING" and r.lease_until>now():
                elapsed=int((monotonic()-t)*1000)
                s.add(TraceSpan(run_id=rid,attempt=r.attempt,node=name,elapsed_ms=elapsed,status=status));s.commit()
                log_event(logging.INFO,"run.stage",r.trace_id or rid,rid,node=name,attempt=r.attempt,
                          elapsed_ms=elapsed,status=status)
def claim(rid):
    with write_session() as s:
        r=locked(s,rid)
        if not r or r.status!="QUEUED": return None
        if r.created_at+timedelta(seconds=config.QUEUE_DEADLINE_SEC)<=now() or (r.deadline_at and r.deadline_at<=now()):
            finalize(s,r,"FAILED","队列等待超时。","QUEUE_TIMEOUT");s.commit();return None
        if not authorized(s,r):
            finalize(s,r,"REJECTED","访问权限已失效。","ACCESS_REVOKED");s.commit();return None
        r.status="RUNNING";r.attempt+=1;r.lease_version+=1;r.lease_until=now()+timedelta(seconds=config.LEASE_SEC)
        if not r.started_at:
            r.started_at=now();r.deadline_at=now()+timedelta(seconds=config.RUN_DEADLINE_SEC)
        r.stage="context";emit(s,r,"stage");s.commit()
        return r.lease_version
def heartbeat(rid,lease,stop):
    while not stop.wait(10):
        try:
            with write_session() as s:
                r=current(s,rid,lease);r.lease_until=now()+timedelta(seconds=config.LEASE_SEC);s.commit()
        except Stale: return
        except Exception:
            logging.warning("Heartbeat failed for run %s", rid)
            return
def load_context(rid,lease):
    with write_session() as s:
        r=current(s,rid,lease)
        ds=s.get(Dataset,r.dataset_id)
        from .sources import ensure_binding
        ensure_binding(s,ds)
        history = s.execute(
            select(Run.status, Run.question, Message.content, Message.confirmed_plan)
            .join(Message, Message.run_id == Run.id)
            .where(Run.id != rid, Run.created_at <= r.created_at,
                   Run.user_id == r.user_id, Run.workspace_id == r.workspace_id,
                   Run.dataset_id == r.dataset_id, Run.semantic_version == r.semantic_version,
                   Run.snapshot_id == r.snapshot_id, Run.conversation_id == r.conversation_id,
                   Message.conversation_id == r.conversation_id, Message.role == "assistant")
            .order_by(Run.created_at.desc(), Message.created_at.desc()).limit(6)
        )
        previous, pending, confirmed_plans = None, [], []
        for status, question, message, confirmed in history:
            if status == "SUCCEEDED":
                if not confirmed:
                    break
                confirmed_plans.append(confirmed)
                previous = confirmed_plans[0]
                continue
            if status != "NEEDS_CLARIFICATION":
                break
            if not confirmed_plans:
                pending.append({"question": question, "clarification": message})
        pending.reverse()
        spec=s.get(SemanticVersion,(r.dataset_id,r.semantic_version)).spec
        from .provider import expand_aliases
        for turn in pending:
            turn["question"]=expand_aliases(turn["question"],spec)
        saved=s.get(PlanCheckpoint,r.id)
        workflow=s.get(GraphState,r.id)
        return {"graph":workflow.payload if workflow else {}, "dates":dataset_dates(ds.date_min,ds.date_max),
                "question":expand_aliases(r.question,spec),"source":ds.source_key,"snapshot":r.snapshot_id,
                "version":r.semantic_version,"previous":previous,"pending":pending,"history":confirmed_plans,"trace_id":r.trace_id or r.id,
                "saved_plan":saved.plan if saved else None,"spec":spec}


def checked_plan(rid,lease,plan):
    from .semantic import QueryPlan
    checked=QueryPlan.model_validate(plan.model_dump())
    if checked.intent=="query":
        with write_session() as s:
            current(s,rid,lease)
            if not s.get(PlanCheckpoint,rid):
                s.add(PlanCheckpoint(run_id=rid,plan=checked.model_dump(mode="json")))
            s.commit()
    return checked

def process(rid):
    lease=claim(rid)
    if lease is None: return
    stop=Event();thread=Thread(target=heartbeat,args=(rid,lease,stop),daemon=True);thread.start()
    token=None
    try:
        ctx=stage(rid,lease,"context",lambda:load_context(rid,lease))
        token=bounds.set(ctx["dates"])
        cache=ctx["graph"]
        def node(name,fn):
            if name in cache:
                return stage(rid,lease,"resume",lambda:cache[name])
            value=stage(rid,lease,name,fn)
            packed=json.dumps(value,default=str,ensure_ascii=False)
            if len(packed.encode())>512*1024:
                raise QueryError("checkpoint exceeds budget")
            with write_session() as s:
                current(s,rid,lease)
                cache[name]=json.loads(packed)
                s.merge(GraphState(run_id=rid,payload=dict(cache)))
                s.commit()
            return value
        if cache.get("brief"):
            from .agents import analyst,review
            brief=cache["brief"]
            sales=node("sales_agent",lambda:analyst("paid_gmv",brief,ctx,rid))
            refunds=node("refund_agent",lambda:analyst("refund_amount",brief,ctx,rid))
            result=node("review_agent",lambda:review([sales,refunds],brief))
            with write_session() as s:
                r=current(s,rid,lease)
                finalize(s,r,"SUCCEEDED",result["summary"],result=result)
                s.commit()
            return
        from .language import prepare
        from .planning import enrich, validate_task
        decision = prepare(ctx)
        # Graph functions are explicit and bounded; LangGraph is used when installed.
        def interpret(state):
            from .semantic import QueryPlan
            cached=cache.get("interpret",{})
            if "corrections" in cached:
                ctx["corrections"]=cached["corrections"]
            if ctx["saved_plan"]:
                return {"plan":stage(rid,lease,"resume",lambda:QueryPlan.model_validate(ctx["saved_plan"]))}
            def propose():
                plan = validate_task(decision or interpret_plan(rid,lease,ctx),ctx.get("analysis"))
                return {"plan":plan.model_dump(mode="json"),"corrections":ctx.get("corrections",[])}
            packed=node("interpret",propose)
            return {"plan":QueryPlan.model_validate(packed.get("plan",packed))}
        def validate(state):
            return {"plan":stage(rid,lease,"validate",lambda:checked_plan(rid,lease,state["plan"]))}
        def compile_node(state):
            from .analytics import Candidate
            compiled=node("compile",lambda:vars(compile_plan(state["plan"],ctx["source"],config.LOCAL)))
            return {"candidate":Candidate(**compiled)}
        def guard_node(state):
            stage(rid,lease,"guard",lambda:guard(state["candidate"],state["plan"],ctx["source"],config.LOCAL));return {}
        def execute_node(state):
            def bounded():
                rows,ms=execute(state["candidate"],state["plan"],ctx["source"])
                return [[v[:256] if isinstance(v,str) else v for v in row] for row in rows],ms
            rows,ms=node("execute",bounded)
            return {"rows":rows,"ms":ms}
        def visualize(state):
            return {"result":node("visualize",lambda:result_envelope(
                rid,state["plan"],state["candidate"],state["rows"],state["ms"],
                ctx["snapshot"],ctx["version"],question=ctx["question"],trace_id=ctx["trace_id"],spec=ctx["spec"]))}
        try:
            from langgraph.graph import StateGraph,START,END
        except ImportError:
            if not config.LOCAL:
                raise
            state={}
            for fn in [interpret,validate]: state.update(fn(state))
            if state["plan"].intent=="query":
                for fn in [compile_node,guard_node,execute_node,visualize]: state.update(fn(state))
        else:
            from typing import TypedDict,Any
            class State(TypedDict,total=False):
                plan:Any
                candidate:Any
                rows:Any
                ms:int
                result:dict
            graph=StateGraph(State)
            for name,fn in [("interpret",interpret),("validate",validate),("compile",compile_node),("guard",guard_node),("execute",execute_node),("visualize",visualize)]: graph.add_node(name,fn)
            graph.add_edge(START,"interpret");graph.add_edge("interpret","validate")
            graph.add_conditional_edges("validate",lambda st:"compile" if st["plan"].intent=="query" else END,{"compile":"compile",END:END})
            for a,b in [("compile","guard"),("guard","execute"),("execute","visualize"),("visualize",END)]: graph.add_edge(a,b)
            state=graph.compile().invoke({})
        plan=state["plan"]
        if plan.intent=="query" and (ctx.get("analysis") or ctx.get("corrections") or ctx["spec"].get("articles")):
            state["result"]=enrich(ctx,plan,state["result"],node)
        with write_session() as s:
            r=current(s,rid,lease)
            if plan.intent=="query":
                r.stage="persist";emit(s,r,"stage")
                finalize(s,r,"SUCCEEDED",state["result"]["summary"],result=state["result"],plan=plan.model_dump(mode="json"))
            else: finalize(s,r,"NEEDS_CLARIFICATION" if plan.intent=="clarify" else "REJECTED",plan.clarification or "无法执行该请求。")
            s.commit()
    except Stale: pass
    except Exception as e:
        try:
            with write_session() as s:
                r=current(s,rid,lease)
                if isinstance(e, ProviderUnavailable):
                    code = e.code if e.code in MODEL_ERRORS else "MODEL_UNAVAILABLE"
                elif isinstance(e, BudgetExceeded):
                    code = "MODEL_BUDGET"
                elif isinstance(e, QueryTimeout):
                    code = "SQL_TIMEOUT"
                elif isinstance(e, ReaderUnavailable):
                    code = "READER_UNAVAILABLE"
                else:
                    code="SQL_POLICY" if isinstance(e,PolicyError) else "QUERY_ERROR" if isinstance(e,QueryError) else "RUN_ERROR"
                message = MODEL_ERRORS.get(code, "查询无法完成，请调整问题或稍后重试。")
                finalize(s,r,"REJECTED" if isinstance(e,PolicyError) else "FAILED",message,code);s.commit()
        except Stale: pass
    finally:
        if token is not None: bounds.reset(token)
        stop.set();thread.join(timeout=1)
def dispatch(rid):
    if config.BROKER:
        from .worker import celery_app
        celery_app.send_task("dataagent.process",args=[rid],retry=False)
    elif config.LOCAL: pool.submit(process,rid)
    else: raise RuntimeError("Redis broker is required")
def reconcile():
    queued=[]
    with write_session() as s:
        rows=s.scalars(select(Run).where(Run.status.in_(ACTIVE)).limit(200).with_for_update(skip_locked=True)).all()
        for r in rows:
            if r.status=="QUEUED":
                if r.created_at+timedelta(seconds=config.QUEUE_DEADLINE_SEC)<=now() or (r.deadline_at and r.deadline_at<=now()):
                    finalize(s,r,"FAILED","队列等待超时。","QUEUE_TIMEOUT")
                else: queued.append(r.id)
            elif r.status=="CANCEL_REQUESTED" and (not r.lease_until or r.lease_until<=now() or r.deadline_at<=now()):
                finalize(s,r,"CANCELLED","任务已取消。")
            elif r.status=="RUNNING" and (not r.lease_until or r.lease_until<=now() or r.deadline_at<=now()):
                if r.attempt<2 and r.deadline_at>now():
                    run_event(s,r,"run.retry","alert","LEASE_EXPIRED")
                    r.status="QUEUED";r.stage="queued";r.lease_version+=1;emit(s,r,"retry");queued.append(r.id)
                else: finalize(s,r,"FAILED","执行中断或超时。","WORKER_TIMEOUT")
        s.commit()
    for rid in queued:
        try: dispatch(rid)
        except Exception:
            logging.warning("Redelivery failed for run %s", rid)
def reconciliation_loop(stop=None):
    refresh_at=monotonic()+900
    while stop is None or not stop.is_set():
        try:
            if config.BROKER and monotonic()>=refresh_at:
                from .worker import celery_app
                celery_app.send_task("dataagent.health",expires=180,retry=False)
                refresh_at=monotonic()+900
            from .briefs import tick
            tick()
        except Exception: logging.exception("Schedule tick failed")
        try: reconcile()
        except Exception:
            logging.error("Run reconciliation failed")
        if stop: stop.wait(5)
        else: sleep(5)
