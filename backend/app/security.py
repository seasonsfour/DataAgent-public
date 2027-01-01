import hashlib, hmac, secrets
from datetime import timedelta
from urllib.parse import urlparse
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import HTTPException, Request
from sqlalchemy import select
from . import config
from .models import AuthSession,User,Membership,Session,now

COOKIE="dataagent_session"
ph=PasswordHasher()
DUMMY_HASH=ph.hash("invalid")
def digest(value): return hashlib.sha256(value.encode()).hexdigest()
def error(status,code,message): raise HTTPException(status,detail={"code":code,"message":message})
def verify_origin(request: Request):
    origin=request.headers.get("origin")
    if not origin:
        ref=request.headers.get("referer","")
        u=urlparse(ref); origin=f"{u.scheme}://{u.netloc}" if u.scheme and u.netloc else ""
    allowed={config.ORIGIN}
    if config.LOCAL: allowed.update(["http://localhost:8000","http://127.0.0.1:8000","http://localhost:5173","http://127.0.0.1:5173"])
    if origin not in allowed: error(403,"ORIGIN_FORBIDDEN","请求来源无效")
def identify(request,s):
    token=request.cookies.get(COOKIE)
    try:
        obj=jwt.decode(token or "",config.SECRET,algorithms=["HS256"],options={"require":["exp","sub","jti"]})
        session=s.scalar(select(AuthSession).where(AuthSession.jti_hash==digest(obj["jti"])))
        user=s.get(User,obj["sub"])
        if not session or session.user_id!=obj["sub"] or session.revoked or session.expires_at<=now() or not user or not user.enabled: raise ValueError()
        return user,session
    except (jwt.PyJWTError,ValueError,TypeError,KeyError): error(401,"UNAUTHENTICATED","请先登录")
def require_csrf(request,s):
    verify_origin(request)
    user,auth=identify(request,s)
    token=request.headers.get("X-CSRF-Token","")
    if not secrets.compare_digest(digest(token),auth.csrf_hash): error(403,"CSRF_INVALID","安全令牌失效，请刷新页面")
    return user,auth
def csrf_for(session_hash):
    # Bound to a single login and stable across reloads in different tabs.
    return hmac.digest(config.SECRET.encode(), b"csrf:" + session_hash.encode(), "sha256").hex()

def new_session(s,user):
    jti=secrets.token_urlsafe(32); csrf=csrf_for(digest(jti)); expiry=now()+timedelta(minutes=30)
    s.add(AuthSession(user_id=user.id,jti_hash=digest(jti),csrf_hash=digest(csrf),expires_at=expiry))
    from datetime import timezone
    token=jwt.encode({"sub":user.id,"jti":jti,"exp":expiry.replace(tzinfo=timezone.utc)},config.SECRET,algorithm="HS256")
    return token,csrf
def member(s,user,wid,admin=False):
    m=s.get(Membership,(wid,user.id))
    if not m: error(404,"NOT_FOUND","资源不存在")
    if admin and m.role!="admin": error(403,"ADMIN_REQUIRED","需要管理员权限")
    return m
