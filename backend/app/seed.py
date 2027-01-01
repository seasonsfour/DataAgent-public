"""Seed fixed synthetic business data and demo identities. Never use real information."""
import argparse, os, sqlite3
from datetime import date, timedelta
from contextlib import closing
from sqlalchemy import select, update
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from . import config
from .models import Base,engine,Session,User,Workspace,Membership,Dataset,SemanticVersion,AuthSession
from .semantic import SPEC, FILTER_VALUES
from .analytics import local_path

def seed_app(*, sync_passwords=False):
    Base.metadata.create_all(engine)
    if config.LOCAL:
        # Local SQLite installations predate Alembic and may already have user history.
        from sqlalchemy import inspect
        with engine.begin() as conn:
            for table, names in (("runs", ("trace_id",)), ("audit_logs", ("trace_id","target_id","code"))):
                existing = {c["name"] for c in inspect(conn).get_columns(table)}
                for name in names:
                    if name not in existing:
                        conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} VARCHAR(50)")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS audit_workspace_time ON audit_logs(workspace_id,created_at)")
    password=os.getenv("DEMO_PASSWORD","123456" if config.LOCAL else "")
    if not password: raise RuntimeError("DEMO_PASSWORD required for initial seed")
    hasher = PasswordHasher()
    with Session.begin() as s:
        for suffix, workspace_name in [("a","星河零售"),("b","云帆商贸")]:
            wid=f"workspace-{suffix}"; did=f"dataset-{suffix}"
            if not s.get(Workspace,wid): s.add(Workspace(id=wid,name=workspace_name));s.flush()
            if not s.get(Dataset,did):
                s.add(Dataset(id=did,workspace_id=wid,name=f"{workspace_name} · 2026 H1",source_key=f"demo_{suffix}",snapshot_id=f"demo-{suffix}-2026h1-v1",date_min="2026-01-01",date_max="2026-06-30"));s.flush()
                s.add(SemanticVersion(dataset_id=did,version=1,spec=SPEC))
            for role in ["admin","analyst"]:
                email=f"{role}.{suffix}@demo.local"
                user=s.scalar(select(User).where(User.email==email))
                if not user:
                    user=User(email=email,password_hash=hasher.hash(password));s.add(user);s.flush()
                elif sync_passwords:
                    try:
                        hasher.verify(user.password_hash, password)
                    except (VerificationError, ValueError):
                        user.password_hash = hasher.hash(password)
                        s.execute(update(AuthSession).where(AuthSession.user_id == user.id).values(revoked=True))
                if not s.get(Membership,(wid,user.id)):
                    s.add(Membership(workspace_id=wid,user_id=user.id,role=role))
def seed_local(source,n=100000):
    path=local_path(source)
    if path.exists():
        with closing(sqlite3.connect(path)) as conn:
            version=conn.execute("PRAGMA user_version").fetchone()[0]
        if version==1: return
    tmp=path.with_suffix(".tmp")
    if tmp.exists(): tmp.unlink()
    offset=0 if source=="demo_a" else 7
    with closing(sqlite3.connect(tmp)) as conn, conn:
        conn.executescript("""
        CREATE TABLE paid_items(business_date TEXT, order_id INTEGER, category TEXT, channel TEXT, region TEXT, quantity INTEGER, line_amount REAL);
        CREATE TABLE refunds(business_date TEXT, refund_id INTEGER, channel TEXT, region TEXT, refund_amount REAL);
        CREATE VIEW v_paid_order_items AS SELECT * FROM paid_items;
        CREATE VIEW v_completed_refunds AS SELECT * FROM refunds;
        """)
        dates=[(date(2026,1,1)+timedelta(days=i)).isoformat() for i in range(181)]
        def items():
            for i in range(1,n+1):
                if i%10 in (0,1): continue
                for j in (1,2,3):
                    qty=(i+j)%5+1
                    yield (dates[(i*17+offset)%181],i,FILTER_VALUES["category"][(i+j+offset)%5],FILTER_VALUES["channel"][(i+offset)%3],FILTER_VALUES["region"][(i//3+offset)%4],qty,qty*((i*13+j*71+offset)%45000+100)/100)
        conn.executemany("INSERT INTO paid_items VALUES (?,?,?,?,?,?,?)",items())
        conn.executemany("INSERT INTO refunds VALUES (?,?,?,?,?)",((dates[(i*17+offset+4)%181],i,FILTER_VALUES["channel"][(i+offset)%3],FILTER_VALUES["region"][(i//3+offset)%4],((i*19+offset)%18000+100)/100) for i in range(13,n+1,13) if i%10 not in (0,1)))
        conn.executescript("CREATE INDEX idx_paid_date ON paid_items(business_date); CREATE INDEX idx_refund_date ON refunds(business_date); PRAGMA user_version=1;")
    tmp.replace(path)
def main(*, sync_passwords=False):
    seed_app(sync_passwords=sync_passwords)
    if config.LOCAL:
        for source in config.SOURCES: seed_local(source)
if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sync-passwords", action="store_true", help="Reset only the four demo logins")
    main(sync_passwords=parser.parse_args().sync_passwords)
