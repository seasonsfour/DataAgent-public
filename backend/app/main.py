import json, logging, threading, time
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import UUID
from fastapi import FastAPI, Request, Response, Header, Query
from fastapi.responses import JSONResponse, StreamingResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from sqlalchemy import select,func,text
from pydantic import BaseModel, Field, ConfigDict
from .models import *
from .security import *
from .runs import ACTIVE,TERMINAL,emit,finalize,dispatch,reconciliation_loop
from .listings import history, admin_listing
from .scope import dataset, conv, run
from .library import router as library_router
from .operations import audit, check_login, log_event, run_event
from . import config

@asynccontextmanager
async def lifespan(app):
    stop=threading.Event()
    if config.LOCAL:
        from .seed import main
        main()
        th=threading.Thread(target=reconciliation_loop,args=(stop,),daemon=True);th.start()
    yield
    stop.set()
    if config.LOCAL: th.join(timeout=2)
app=FastAPI(title="DataAgent API",version="1.1.0",lifespan=lifespan)
P="/api/v1"
from .briefs import router as brief_router
app.include_router(brief_router, prefix=P+"/workspaces/{wid}")
app.include_router(library_router, prefix=P+"/workspaces/{wid}")
@app.middleware("http")
async def trace(request,call_next):
    request.state.trace_id=uid()
    started=time.monotonic()
    try:
        response=await call_next(request)
    except Exception as exc:
        response=await unexpected(request,exc)
    if response.status_code >= 400:
        log_event(logging.ERROR if response.status_code >= 500 else logging.WARNING,
                  "http_error", request.state.trace_id, status=response.status_code,
                  route=getattr(request.scope.get("route"), "path", "unknown"),
                  elapsed_ms=int((time.monotonic()-started)*1000))
    response.headers["X-Trace-ID"]=request.state.trace_id
    if request.url.path.startswith(P): response.headers["Cache-Control"]="no-store"
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["Referrer-Policy"]="same-origin"
    return response
@app.exception_handler(HTTPException)
async def handle(request,exc):
    detail=exc.detail if isinstance(exc.detail,dict) else {"code":"HTTP_ERROR","message":str(exc.detail)}
    return JSONResponse({"error":{**detail,"trace_id":request.state.trace_id}},status_code=exc.status_code)
@app.exception_handler(RequestValidationError)
async def invalid(request,exc):
    return JSONResponse({"error":{"code":"INVALID_INPUT","message":"请求参数不合法","trace_id":request.state.trace_id}},status_code=422)
@app.exception_handler(Exception)
async def unexpected(request,exc):
    return JSONResponse({"error":{"code":"INTERNAL_ERROR","message":"服务暂时不可用","trace_id":request.state.trace_id}},status_code=500)

class Input(BaseModel): model_config=ConfigDict(extra="forbid")
class Login(Input):
    email:str=Field(min_length=3,max_length=254)
    password:str=Field(min_length=1,max_length=256)
class NewConversation(Input):
    dataset_id:str=Field(max_length=36)
    title:str=Field(default="新分析",min_length=1,max_length=120)
class Rename(Input): title:str=Field(min_length=1,max_length=120)
class Question(Input): question:str=Field(min_length=1,max_length=2000)
class Role(Input): role: str=Field(pattern="^(admin|analyst)$")

def profile(s,u,csrf):
    rows=s.execute(select(Membership,Workspace).join(Workspace,Membership.workspace_id==Workspace.id).where(Membership.user_id==u.id)).all()
    return {"id":u.id,"email":u.email,"csrf_token":csrf,"memberships":[{"workspace_id":w.id,"name":w.name,"role":m.role} for m,w in rows]}
@app.post(P+"/auth/login")
def login(body:Login,request:Request,response:Response):
    verify_origin(request)
    check_login(request)
    with write_session() as s:
        u=s.scalar(select(User).where(User.email==body.email.strip().lower()))
        try: valid=ph.verify(u.password_hash if u else DUMMY_HASH,body.password)
        except (VerificationError,ValueError): valid=False
        if not u or not u.enabled or not valid:
            audit(s,u.id if u else None,None,"login",None,request.state.trace_id,"denied");s.commit()
            error(401,"INVALID_CREDENTIALS","账号或密码错误")
        token,csrf=new_session(s,u)
        audit(s,u.id,None,"login",None,request.state.trace_id);s.commit()
        response.set_cookie(COOKIE,token,httponly=True,secure=config.SECURE_COOKIE,samesite="lax",max_age=1800,path="/")
        return profile(s,u,csrf)
@app.get(P+"/auth/me")
def me(request:Request):
    verify_origin(request)
    with write_session() as s:
        u, a = identify(request, s)
        csrf = csrf_for(a.jti_hash)
        if a.csrf_hash != digest(csrf):
            a.csrf_hash = digest(csrf)
            s.commit()
        return profile(s,u,csrf)
@app.post(P+"/auth/logout")
def logout(request:Request,response:Response):
    with write_session() as s:
        u,a=require_csrf(request,s);a.revoked=True;audit(s,u.id,None,"logout",None,request.state.trace_id);s.commit()
    response.delete_cookie(COOKIE,path="/");return {"ok":True}

def ds_json(d):
    data={k:getattr(d,k) for k in ["id","name","snapshot_id","date_min","date_max","semantic_version"]}
    data["description"]="零售订单与已完成退款，按上海时区统计。销售按支付日、退款按完成日归属，支持地区和渠道分析，商品类别仅用于销售。"
    return data
def conv_json(c): return {k:getattr(c,k) for k in ["id","title","dataset_id","created_at"]}
def run_json(r): return {"run_id":r.id,"trace_id":r.trace_id or r.id,"status":r.status,"stage":r.stage,"message":r.message,"error_code":r.error_code,"created_at":r.created_at.isoformat(),"attempt":r.attempt,"result_available":r.status=="SUCCEEDED"}
@app.get(P+"/workspaces/{wid}/datasets")
def datasets(wid:str,request:Request):
    with Session() as s:
        u,_=identify(request,s);member(s,u,wid)
        return [ds_json(d) for d in s.scalars(select(Dataset).where(Dataset.workspace_id==wid,Dataset.enabled==True)).all()]
@app.get(P+"/workspaces/{wid}/datasets/{did}/semantic")
def semantic(wid:str,did:str,request:Request):
    with Session() as s:
        u,_=identify(request,s);member(s,u,wid);d=dataset(s,wid,did)
        v=s.get(SemanticVersion,(d.id,d.semantic_version))
        return {**ds_json(d),**v.spec}
@app.get(P+"/workspaces/{wid}/conversations")
def conversations(wid: str, request: Request, limit: int = Query(20, ge=1, le=100),
                  offset: int = Query(0, ge=0), q: str = Query("", max_length=120),
                  dataset_id: str = Query("", max_length=36), status: str = Query("", max_length=24)):
    with Session() as s:
        u, _ = identify(request, s)
        member(s, u, wid)
        return history(s, wid, u.id, limit, offset, q.strip(), dataset_id, status)

@app.post(P+"/workspaces/{wid}/conversations",status_code=201)
def create_conv(wid:str,body:NewConversation,request:Request):
    with write_session() as s:
        u,_=require_csrf(request,s);member(s,u,wid);dataset(s,wid,body.dataset_id)
        c=Conversation(workspace_id=wid,user_id=u.id,dataset_id=body.dataset_id,title=body.title.strip() or "新分析")
        s.add(c);s.flush()
        audit(s,u.id,wid,"conversation.create",c.id,request.state.trace_id)
        s.commit();return conv_json(c)
@app.get(P+"/workspaces/{wid}/conversations/{cid}")
def get_conv(wid:str,cid:str,request:Request):
    with Session() as s:
        u,_=identify(request,s);return conv_json(conv(s,u,wid,cid))
@app.patch(P+"/workspaces/{wid}/conversations/{cid}")
def rename_conv(wid:str,cid:str,body:Rename,request:Request):
    with write_session() as s:
        u,_=require_csrf(request,s);c=conv(s,u,wid,cid,True);c.title=body.title.strip() or "新分析"
        audit(s,u.id,wid,"conversation.rename",cid,request.state.trace_id)
        s.commit();return conv_json(c)
@app.delete(P+"/workspaces/{wid}/conversations/{cid}")
def delete_conv(wid:str,cid:str,request:Request):
    with write_session() as s:
        u,_=require_csrf(request,s);c=conv(s,u,wid,cid,True);c.deleted=True
        audit(s,u.id,wid,"conversation.delete",cid,request.state.trace_id)
        for r in s.scalars(select(Run).where(Run.conversation_id==cid,Run.status.in_(ACTIVE)).with_for_update()).all():
            if r.status=="QUEUED": finalize(s,r,"CANCELLED","会话已删除")
            elif r.status=="RUNNING": r.status="CANCEL_REQUESTED";emit(s,r,"stage")
        s.commit();return {"ok":True}
@app.get(P+"/workspaces/{wid}/conversations/{cid}/messages")
def messages(wid: str, cid: str, request: Request, limit: int = Query(100, ge=1, le=100),
             offset: int = Query(0, ge=0), latest: bool = False, before: str = Query("", max_length=36)):
    with Session() as s:
        u, _ = identify(request, s)
        conv(s, u, wid, cid)
        stmt = select(Message, Run).join(Run, Message.run_id == Run.id).where(
            Message.conversation_id == cid, Run.user_id == u.id, Run.workspace_id == wid, Run.conversation_id == cid)
        if before:
            anchor = s.scalar(select(Message).where(Message.id == before, Message.conversation_id == cid))
            if not anchor:
                error(404, "NOT_FOUND", "消息不存在")
            stmt = stmt.where((Message.created_at < anchor.created_at) |
                              ((Message.created_at == anchor.created_at) & (Message.id < anchor.id)))
            latest = True
        order = (Message.created_at.desc(), Message.id.desc()) if latest else (Message.created_at, Message.id)
        pairs = s.execute(stmt.order_by(*order).offset(offset).limit(limit)).all()
        if latest:
            pairs.reverse()
        return [{"id": m.id, "role": m.role, "content": m.content, "created_at": m.created_at,
                 "run": run_json(r)} for m, r in pairs]

@app.post(P+"/workspaces/{wid}/conversations/{cid}/runs",status_code=202)
def submit(wid:str,cid:str,body:Question,request:Request,idempotency_key:str=Header(alias="Idempotency-Key")):
    try: key=str(UUID(idempotency_key))
    except ValueError: error(422,"INVALID_IDEMPOTENCY","幂等键必须为 UUID")
    q=body.question.strip()
    if not q: error(422,"INVALID_INPUT","问题不能为空")
    with write_session() as s:
        u,_=require_csrf(request,s)
        # Serialize per-user concurrency and per-conversation context.
        s.scalar(select(User).where(User.id==u.id).with_for_update())
        c=conv(s,u,wid,cid,True)
        d=s.scalar(select(Dataset).where(Dataset.id==c.dataset_id).with_for_update(read=True).execution_options(populate_existing=True))
        if not d or not d.enabled or d.workspace_id!=wid: error(404,"NOT_FOUND","数据集不存在")
        h=digest(json.dumps([cid,d.id,q],ensure_ascii=False))
        old=s.scalar(select(Run).where(Run.workspace_id==wid,Run.user_id==u.id,Run.idempotency_key==key))
        if old:
            if old.input_hash!=h: error(409,"IDEMPOTENCY_CONFLICT","幂等键已用于另一请求")
            request.state.trace_id = old.trace_id or old.id
            return run_json(old)
        if s.scalar(select(func.count()).select_from(Run).where(Run.conversation_id==cid,Run.status.in_(ACTIVE))): error(409,"ACTIVE_RUN","该会话已有活动任务")
        if s.scalar(select(func.count()).select_from(Run).where(Run.user_id==u.id,Run.status.in_(ACTIVE)))>=2: error(429,"CONCURRENT_LIMIT","同时最多执行两个任务")
        if s.scalar(select(func.count()).select_from(Run).where(Run.user_id==u.id,Run.created_at>=now()-timedelta(minutes=1)))>=10: error(429,"RATE_LIMIT","每分钟最多提交十次")
        r=Run(workspace_id=wid,user_id=u.id,conversation_id=cid,dataset_id=d.id,semantic_version=d.semantic_version,snapshot_id=d.snapshot_id,question=q,idempotency_key=key,input_hash=h)
        r.trace_id=request.state.trace_id
        s.add(r);s.flush();s.add(Message(conversation_id=cid,run_id=r.id,role="user",content=q));emit(s,r,"queued")
        run_event(s,r,"run.submit","success")
        if c.title=="新分析": c.title=q[:45]
        s.commit();out=run_json(r)
    try: dispatch(r.id)
    except Exception:
        with write_session() as s:
            run_event(s,r,"run.delivery","alert","BROKER_UNAVAILABLE")
            s.commit()
    return out
@app.get(P+"/workspaces/{wid}/runs/{rid}")
def get_run(wid:str,rid:str,request:Request):
    with Session() as s:
        u,_=identify(request,s);return run_json(run(s,u,wid,rid))
@app.get(P+"/workspaces/{wid}/runs/{rid}/result")
def get_result(wid:str,rid:str,request:Request):
    with Session() as s:
        u,_=identify(request,s);r=run(s,u,wid,rid)
        if r.status!="SUCCEEDED": error(409,"RESULT_UNAVAILABLE","结果尚不可用")
        result=s.get(RunResult,rid)
        if not result: error(409,"RESULT_UNAVAILABLE","结果尚不可用")
        return result.result_json
@app.post(P+"/workspaces/{wid}/runs/{rid}/cancel")
def cancel(wid:str,rid:str,request:Request):
    with write_session() as s:
        u,_=require_csrf(request,s);r=run(s,u,wid,rid,True)
        if r.status in ("QUEUED","RUNNING"):
            run_event(s,r,"run.cancel","requested")
        if r.status=="QUEUED": finalize(s,r,"CANCELLED","任务已取消。")
        elif r.status=="RUNNING": r.status="CANCEL_REQUESTED";emit(s,r,"stage")
        s.commit();return run_json(r)
@app.get(P+"/workspaces/{wid}/runs/{rid}/events")
def events(wid:str,rid:str,request:Request,after:int=Query(0,ge=0)):
    with Session() as s:
        u,_=identify(request,s);run(s,u,wid,rid)
    try:
        cursor = int(request.headers.get("last-event-id", after))
    except ValueError:
        cursor = after
    if not 0 <= cursor <= 2**63-1:
        cursor = after if after <= 2**63-1 else 0
    def stream():
        seq=cursor;heartbeat=time.monotonic()
        while True:
            with Session() as s:
                try: u,_=identify(request,s);r=run(s,u,wid,rid)
                except HTTPException: return
                items=s.scalars(select(RunEvent).where(RunEvent.run_id==rid,RunEvent.seq>seq).order_by(RunEvent.seq)).all()
                status=r.status
                batch=[(e.seq,e.event_type,e.payload) for e in items]
            for n,kind,payload in batch:
                seq=n;yield f"id: {n}\nevent: {kind}\ndata: {json.dumps(payload,ensure_ascii=False)}\n\n"
            if status in TERMINAL: return
            if time.monotonic()-heartbeat>15: yield ": heartbeat\n\n";heartbeat=time.monotonic()
            time.sleep(.5)
    return StreamingResponse(stream(),media_type="text/event-stream",headers={"X-Accel-Buffering":"no","Cache-Control":"no-cache"})

@app.get(P+"/workspaces/{wid}/admin/runs")
def admin_runs(wid: str, request: Request, limit: int = Query(20, ge=1, le=100),
               offset: int = Query(0, ge=0), status: str = Query("", max_length=24),
               error_code: str = Query("", max_length=50), run_id: str = Query("", max_length=36)):
    with Session() as s:
        u, _ = identify(request, s)
        member(s, u, wid, True)
        return admin_listing(s, wid, limit, offset, status, error_code.strip(), run_id.strip())

@app.get(P+"/workspaces/{wid}/admin/audit")
def audit_events(wid:str,request:Request,alerts:bool=False,limit:int=Query(20,ge=1,le=100),
                 trace_id:str=Query("",max_length=36)):
    with Session() as s:
        u,_=identify(request,s);member(s,u,wid,True)
        stmt=select(AuditLog).where(AuditLog.workspace_id==wid)
        if alerts:
            stmt=stmt.where(AuditLog.outcome.in_(("alert","failed")))
        if trace_id:
            stmt=stmt.where(AuditLog.trace_id==trace_id)
        rows=s.scalars(stmt.order_by(AuditLog.created_at.desc(),AuditLog.id).limit(limit))
        return [{k:getattr(row,k) for k in ("id","created_at","action","actor_id","target_id","trace_id","outcome","code")} for row in rows]

@app.get(P+"/workspaces/{wid}/admin/members")
def members(wid:str,request:Request):
    with Session() as s:
        u,_=identify(request,s);member(s,u,wid,True)
        rows=s.execute(select(Membership,User).join(User,Membership.user_id==User.id).where(Membership.workspace_id==wid)).all()
        return [{"user_id":usr.id,"email":usr.email,"role":m.role} for m,usr in rows]
@app.patch(P+"/workspaces/{wid}/admin/members/{member_id}")
def change_member(wid:str,member_id:str,body:Role,request:Request):
    with write_session() as s:
        u,_=require_csrf(request,s);s.scalar(select(Workspace).where(Workspace.id==wid).with_for_update())
        member(s,u,wid,True);m=s.get(Membership,(wid,member_id))
        if not m: error(404,"NOT_FOUND","成员不存在")
        if m.role=="admin" and body.role=="analyst" and s.scalar(select(func.count()).select_from(Membership).where(Membership.workspace_id==wid,Membership.role=="admin"))<=1:
            error(409,"LAST_ADMIN","不能移除最后一名管理员")
        m.role=body.role
        audit(s,u.id,wid,"change_role",member_id,request.state.trace_id,code=body.role)
        s.commit()
        return {"user_id":member_id,"role":m.role}
@app.get(P+"/health/live")
@app.get("/health/live")
def live(): return {"status":"ok"}
@app.get(P+"/health/ready")
@app.get("/health/ready")
def ready():
    try:
        with Session() as s: s.execute(text("SELECT 1"))
        if config.BROKER:
            import redis
            redis.Redis.from_url(config.BROKER,socket_connect_timeout=1,socket_timeout=1).ping()
        return {"status":"ready"}
    except Exception: return JSONResponse({"status":"unavailable"},status_code=503)

# Nginx serves the production bundle. Local installs can use that same build
# or the dependency-free client, which remains available at /local/index.html.
static = config.ROOT / "frontend" / "local"
dist = config.ROOT / "frontend" / "dist"
if static.exists():
    app.mount("/local", StaticFiles(directory=static), name="local")
if config.LOCAL and (dist / "index.html").is_file() and (dist / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    @app.get("/login", include_in_schema=False)
    @app.get("/w/{route:path}", include_in_schema=False)
    def workspace_index():
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
elif static.exists():
    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(static / "index.html")
