from uuid import uuid4
from datetime import timedelta
from sqlalchemy import select
from app.models import Session,Run,Message,User,Conversation,now,write_session,RunResult
from app.runs import claim,process,finalize,current,Stale,emit
from app.security import digest
from app.seed import seed_app
import pytest

def make_run():
    seed_app()
    with write_session() as s:
        u=s.scalar(select(User).where(User.email=="analyst.a@demo.local"))
        c=Conversation(workspace_id="workspace-a",dataset_id="dataset-a",user_id=u.id,title="state test")
        s.add(c);s.flush()
        r=Run(workspace_id=c.workspace_id,user_id=u.id,conversation_id=c.id,dataset_id=c.dataset_id,semantic_version=1,snapshot_id="demo-a-2026h1-v1",question="2026年6月销售额",idempotency_key=str(uuid4()),input_hash=digest("test"))
        s.add(r);s.flush();s.add(Message(conversation_id=c.id,run_id=r.id,role="user",content=r.question));emit(s,r,"queued");s.commit();return r.id
def test_cancel_before_claim():
    rid=make_run()
    with write_session() as s:
        r=s.get(Run,rid);finalize(s,r,"CANCELLED","已取消");s.commit()
    assert claim(rid) is None
    process(rid)
    with Session() as s:
        assert s.get(Run,rid).status=="CANCELLED" and s.get(RunResult,rid) is None
def test_stale_lease_cannot_write():
    rid=make_run();lease=claim(rid)
    assert lease==1 and claim(rid) is None
    with write_session() as s:
        r=s.get(Run,rid);r.lease_version+=1;s.commit()
    with write_session() as s:
        with pytest.raises(Stale): current(s,rid,lease)
    with write_session() as s:
        r=s.get(Run,rid);r.status="CANCEL_REQUESTED";s.commit()
    with write_session() as s:
        with pytest.raises(Stale): current(s,rid,lease+1)
    with Session() as s: assert s.get(Run,rid).status=="CANCELLED"

