"""Deployment-only source registration. Never accept connection strings over the web API."""
import argparse
import hmac
from sqlalchemy import select
from . import config
from .models import Dataset, SourceCheck, SemanticVersion, Workspace, write_session, now
from .semantic import SPEC,bounds,dataset_dates
from .analytics import compile_plan, execute
from .provider import resolve_plan


def binding(source):
    value = config.SOURCE_BINDINGS[source] + "\n" + config.SOURCES[source]
    return hmac.digest(config.SECRET.encode(),value.encode(),"sha256").hex()


def ensure_binding(session, dataset):
    from .analytics import ReaderUnavailable
    key=dataset.source_key
    if config.LOCAL:
        return
    if config.SOURCE_BINDINGS.get(key)!=dataset.workspace_id:
        raise ReaderUnavailable("invalid binding")
    if key.startswith("ext_"):
        check=session.get(SourceCheck,dataset.id)
        if (not check or not check.healthy or check.decision!="approved"
                or not hmac.compare_digest(check.binding or "",binding(key))):
            raise ReaderUnavailable("reader needs approval")


def postgres_probe(key):
    import psycopg
    with psycopg.connect(config.SOURCES[key],connect_timeout=3) as conn:
        if conn.execute("SHOW transaction_read_only").fetchone()[0] != "on":
            raise ValueError("read-only default required")
        timeout=conn.execute("SELECT setting::int FROM pg_settings WHERE name='statement_timeout'").fetchone()[0]
        if not 0 < timeout <= 5000:
            raise ValueError("bounded reader timeout required")
        conn.execute("SET LOCAL search_path=pg_catalog")
        role,privileged=conn.execute("""SELECT current_user, rolsuper OR rolcreaterole OR rolcreatedb
            OR rolreplication OR rolbypassrls FROM pg_roles WHERE rolname=current_user""").fetchone()
        if role!=key+"_reader" or privileged:
            raise ValueError("reader role")
        if conn.execute("SELECT has_schema_privilege(current_user,%s,'CREATE')",(key,)).fetchone()[0]:
            raise ValueError("schema permission")
        extras=conn.execute("""SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE left(n.nspname,3)<>'pg_' AND n.nspname<>'information_schema' AND c.relkind IN ('r','p','v','m','f')
            AND (has_table_privilege(current_user,c.oid,'INSERT,UPDATE,DELETE,TRUNCATE')
              OR (has_table_privilege(current_user,c.oid,'SELECT') AND
                 (n.nspname<>%s OR c.relname NOT IN ('v_paid_order_items','v_completed_refunds'))))""",(key,)).fetchone()[0]
        if extras:
            raise ValueError("unexpected privileges")

def probe(key):
    if not config.mysql(key):
        postgres_probe(key)
    for question in ("今天各地区销售额和订单数","今天各渠道退款金额","今天各品类销量"):
        plan=resolve_plan(question)
        execute(compile_plan(plan,key),plan,key)


def register(key,label=None,snapshot=None,start=None,end=None,description=None):
    if config.LOCAL or key not in config.SOURCES or not config.SOURCES[key]:
        raise SystemExit("Expected a configured reader")
    wid=config.SOURCE_BINDINGS[key]
    with write_session() as s:
        if not s.scalar(select(Workspace).where(Workspace.id==wid).with_for_update()):
            raise SystemExit("Workspace not found")
        ds=s.scalar(select(Dataset).where(Dataset.source_key==key).with_for_update())
        if not ds:
            if not key.startswith("ext_") or not label or not snapshot or max(len(label),len(snapshot))>100:
                raise SystemExit("New sources need a display name and snapshot ID")
            start,end=start or "2026-01-01",end or "2026-06-30"
            dataset_dates(start,end)
            if description and len(description)>500: raise SystemExit("Description too long")
            ds=Dataset(id="ds-"+key,name=label,source_key=key,workspace_id=wid,snapshot_id=snapshot,
                       date_min=start,date_max=end,semantic_version=1,enabled=False)
            s.add(ds)
            s.flush()
            s.add(SemanticVersion(dataset_id=ds.id,version=1,spec={**SPEC,"examples":["今天各渠道销售额","今天各地区销售件数"],**({"description":description} if description else {})}))
        if (start and start!=ds.date_min) or (end and end!=ds.date_max) or ds.workspace_id!=wid or (snapshot and ds.snapshot_id!=snapshot):
            raise SystemExit("Workspace or snapshot changed. Use a new source ID.")
        check=s.get(SourceCheck,ds.id)
        if not check:
            check=SourceCheck(dataset_id=ds.id,decision="approved" if ds.enabled else "pending")
            s.add(check)
        if key.startswith("ext_") and check.binding!=binding(key):
            check.decision="pending"
            ds.enabled=False
        check.binding=binding(key)
        token=bounds.set(dataset_dates(ds.date_min,ds.date_max))
        try:
            probe(key)
            check.healthy=True
        except Exception as exc:
            import sys
            print("Probe failed:",type(exc).__name__,getattr(exc,"sqlstate",None),file=sys.stderr)
            check.healthy=False
            if key.startswith("ext_") and ds.enabled:
                ds.enabled=False
                check.decision="pending"
        finally:
            bounds.reset(token)
        check.checked_at=now()
        s.commit()
        print(ds.id,check.decision,"healthy" if check.healthy else "unavailable")
        return check.healthy


def refresh():
    from .models import Session
    with Session() as session:
        keys=list(session.scalars(select(Dataset.source_key)))
    for key in keys:
        if key in config.SOURCES and config.SOURCES[key]:
            try: register(key)
            except (Exception,SystemExit):
                import logging
                logging.warning("Reader check failed for %s",key)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("key",choices=list(config.SOURCES))
    cli.add_argument("--name",dest="label")
    cli.add_argument("--snapshot")
    cli.add_argument("--start")
    cli.add_argument("--end")
    cli.add_argument("--description")
    args=cli.parse_args()
    if not register(**vars(args)):
        raise SystemExit(1)
