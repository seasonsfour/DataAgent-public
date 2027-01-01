"""MySQL 8 readers use a pre-approved database and a SELECT-only account."""
import re
from contextlib import contextmanager
from urllib.parse import unquote,urlsplit
from . import config


@contextmanager
def reader(key):
    import pymysql
    from .analytics import QueryTimeout,ReaderUnavailable,PolicyError
    uri=config.SOURCES[key]
    u=urlsplit(uri)
    if not config.approved(uri) or u.path!="/"+key or u.username!=key+"_reader":
        raise PolicyError("invalid database")
    try:
        with pymysql.connect(host=u.hostname,port=u.port or 3306,user=u.username,
                password=unquote(u.password or ""),database=key,charset="utf8mb4",
                connect_timeout=3,read_timeout=6,write_timeout=3,autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SET SESSION MAX_EXECUTION_TIME=5000")
                cur.execute("START TRANSACTION READ ONLY")
                cur.execute("SELECT CURRENT_USER(),CURRENT_ROLE()")
                account,roles=cur.fetchone()
                if account.split("@")[0]!=key+"_reader" or roles!="NONE":
                    raise PolicyError("unexpected reader permissions")
                cur.execute("SHOW GRANTS")
                required={f"GRANT SELECT ON `{key}`.`{view}`" for view in ("v_paid_order_items","v_completed_refunds")}
                grants=set()
                for (grant,) in cur.fetchall():
                    if " WITH GRANT OPTION" in grant: raise PolicyError("unexpected grant")
                    grants.add(grant.split(" TO ")[0])
                if grants-{"GRANT USAGE ON *.*"}!=required: raise PolicyError("unexpected grant")
                yield cur
    except pymysql.MySQLError as exc:
        if exc.args[0] in (3024,1317): raise QueryTimeout("statement timed out") from None
        raise ReaderUnavailable("MySQL unavailable") from None


def query(key,candidate,limit):
    with reader(key) as cur:
        sql=re.sub(r":([a-zA-Z_][a-zA-Z0-9_]*)",r"%(\1)s",candidate.sql)
        cur.execute(sql,candidate.params)
        return cur.fetchmany(limit)
