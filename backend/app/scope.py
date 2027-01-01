"""Shared server-side checks for owned resources."""
from sqlalchemy import select
from .models import Dataset, Conversation, Run
from .security import member, error

def dataset(s,wid,did):
    d=s.get(Dataset,did)
    if not d or not d.enabled or d.workspace_id!=wid: error(404,"NOT_FOUND","数据集不存在")
    return d
def conv(s,u,wid,cid,lock=False):
    member(s,u,wid)
    stmt=select(Conversation).where(Conversation.id==cid)
    c=s.scalar(stmt.with_for_update() if lock else stmt)
    if not c or c.deleted or c.workspace_id!=wid or c.user_id!=u.id: error(404,"NOT_FOUND","会话不存在")
    dataset(s,wid,c.dataset_id);return c
def run(s,u,wid,rid,lock=False):
    member(s,u,wid)
    stmt=select(Run).where(Run.id==rid)
    r=s.scalar(stmt.with_for_update() if lock else stmt)
    if not r or r.workspace_id!=wid or r.user_id!=u.id: error(404,"NOT_FOUND","任务不存在")
    conv(s,u,wid,r.conversation_id);return r
