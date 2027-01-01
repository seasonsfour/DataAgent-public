"""Metadata-only application events and a shared sliding login window."""
from functools import lru_cache
from hashlib import sha256
import json
import logging
import os
import threading
import time

from . import config
from .models import AuditLog, uid
from .security import error


def audit(s, actor, wid, action, target, trace, outcome="success", code=None):
    s.add(AuditLog(actor_id=actor, workspace_id=wid, action=action,
                   target_id=target, trace_id=trace, outcome=outcome, code=code))


def log_event(level, event, trace_id=None, run_id=None, **metadata):
    logging.log(level, json.dumps(dict(event=event, trace_id=trace_id, run_id=run_id, **metadata),
                                  separators=(",", ":")))


def run_event(s, run, action, outcome, code=None):
    trace = run.trace_id or run.id
    audit(s, run.user_id, run.workspace_id, action, run.id, trace, outcome, code)
    if outcome in ("alert", "failed"):
        log_event(logging.WARNING, action, trace, run.id, status=run.status, code=code, attempt=run.attempt)


WINDOW = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - 60000)
if redis.call('ZCARD', KEYS[1]) >= 10 then return 0 end
redis.call('ZADD', KEYS[1], now, ARGV[1])
redis.call('EXPIRE', KEYS[1], 60)
return 1
"""
login_lock = threading.Lock()
login_times = {}


@lru_cache(maxsize=1)
def shared_store(url):
    from redis import Redis
    return Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)


def check_login(request):
    ip = request.client.host if request.client else "unknown"
    if os.getenv("TRUST_NGINX") == "true":
        ip = request.headers.get("x-real-ip", ip)
    if config.BROKER:
        try:
            key = "dataagent:login:" + sha256(ip.encode()).hexdigest()
            allowed = shared_store(config.BROKER).eval(WINDOW, 1, key, uid())
        except Exception:
            log_event(logging.ERROR, "login_store_unavailable", request.state.trace_id)
            error(503, "LOGIN_UNAVAILABLE", "登录服务暂时不可用，请稍后再试")
    else:
        with login_lock:
            t = time.monotonic()
            for k in list(login_times):
                login_times[k] = [x for x in login_times[k] if t-x < 60]
                if not login_times[k]:
                    del login_times[k]
            attempts = login_times.setdefault(ip, [])
            allowed = len(attempts) < 10
            if allowed:
                attempts.append(t)
    if not allowed:
        log_event(logging.WARNING, "login_limited", request.state.trace_id)
        error(429, "LOGIN_LIMIT", "请稍后再试")
