import json, sqlite3, time
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from . import config
from .semantic import METRICS, DIMENSIONS, QueryPlan
from .summary import scope_text, summarize

class PolicyError(Exception): pass
class QueryError(Exception): pass
class QueryTimeout(QueryError): pass
class ReaderUnavailable(QueryError): pass
@dataclass(frozen=True)
class Candidate:
    sql: str
    params: dict
    columns: list[str]

def compile_plan(plan: QueryPlan, source: str, local: bool=False) -> Candidate:
    if source not in config.SOURCES or plan.intent!="query": raise PolicyError("invalid scope")
    plan=QueryPlan.model_validate(plan.model_dump())
    view=METRICS[plan.metric_ids[0]]["view"]
    time_expr = {
      "day":"business_date",
      "week": "date(business_date, '-' || ((CAST(strftime('%w', business_date) AS INTEGER)+6)%7) || ' days')" if local else "CAST(DATE_TRUNC('week', business_date) AS DATE)",
      "month":"date(business_date, 'start of month')" if local else "CAST(DATE_TRUNC('month', business_date) AS DATE)",
    }
    mysql=not local and config.mysql(source)
    if mysql:
        time_expr.update(week="DATE_SUB(business_date, INTERVAL WEEKDAY(business_date) DAY)",
                         month="DATE_SUB(business_date, INTERVAL (DAYOFMONTH(business_date)-1) DAY)")
    dims=[time_expr.get(d,d) for d in plan.dimensions]
    projections=[f"{e} AS {d}" for e,d in zip(dims,plan.dimensions)]
    for m in plan.metric_ids:
        formula=METRICS[m]["formula"]
        if local and m=="aov": formula="1.0 * SUM(line_amount) / NULLIF(COUNT(DISTINCT order_id), 0)"
        projections.append(f"{formula} AS {m}")
    table=view if local else f"{source}.{view}"
    params={"start_date":plan.date_range.start.isoformat(),"end_date":plan.date_range.end_exclusive.isoformat()}
    predicates=["business_date >= :start_date","business_date < :end_date"]
    for i,f in enumerate(plan.filters):
        vals=[f.value] if isinstance(f.value,str) else f.value
        keys=[]
        for j,v in enumerate(vals):
            key=f"filter_{i}_{j}"; params[key]=v; keys.append(":"+key)
        predicates.append(f"{f.field} = {keys[0]}" if f.op=="eq" else f"{f.field} IN ({', '.join(keys)})")
    cols=plan.dimensions+plan.metric_ids
    sql=f"SELECT {', '.join(projections)} FROM {table} WHERE {' AND '.join(predicates)}"
    if dims: sql+=" GROUP BY "+", ".join(dims)
    # Empty input must not create a synthetic COUNT = 0 KPI.
    else: sql+=" HAVING COUNT(*) > 0"
    sorting=[f"{o.field} {o.direction.upper()} NULLS LAST" for o in plan.order_by]
    if plan.per_group:
        sorting.insert(0,plan.dimensions[0]+" ASC")
    sorting += [f"{d} ASC" for d in plan.dimensions if d not in {o.field for o in plan.order_by}]
    if mysql:
        sorting=[part for item in sorting for part in (item.split()[0]+" IS NULL",item.removesuffix(" NULLS LAST"))]
    if sorting: sql+=" ORDER BY "+", ".join(sorting)
    # Probe an extra row to make truncation explicit.
    sql+=f" LIMIT {plan.limit+1}"
    if plan.position:
        sql+=f" OFFSET {plan.position-1}"
    return Candidate(sql,params,cols)

def guard(candidate: Candidate, plan: QueryPlan, source: str, local: bool=False):
    expected=compile_plan(plan,source,local)
    # Stronger than a syntax-only allowlist: only exact trusted template and bound values.
    if candidate!=expected: raise PolicyError("candidate differs from canonical plan")
    try:
        import sqlglot
        from sqlglot import exp
    except ImportError:
        if not local: raise PolicyError("SQL AST validator unavailable")
        return
    try:
        stmts=sqlglot.parse(candidate.sql,read="sqlite" if local else "mysql" if config.mysql(source) else "postgres")
        if len(stmts)!=1 or type(stmts[0]) is not exp.Select: raise PolicyError("one SELECT required")
        stmt=stmts[0]
        tables=list(stmt.find_all(exp.Table))
        expected_view=METRICS[plan.metric_ids[0]]["view"]
        if len(tables)!=1 or tables[0].name!=expected_view or tables[0].db!=("" if local else source):
            raise PolicyError("unauthorized view")
        if any(stmt.find_all(exp.Subquery,exp.Join,exp.CTE,exp.Union,exp.Into)):
            raise PolicyError("unsupported SQL shape")
    except PolicyError: raise
    except Exception as exc: raise PolicyError("invalid AST") from exc

def local_path(source):
    if source not in config.SOURCES: raise PolicyError("invalid source")
    return config.LOCAL_DIR / f"{source}.db"

def execute(candidate, plan, source):
    local=config.LOCAL
    guard(candidate,plan,source,local)
    start=time.monotonic()
    try:
        if local:
            uri=local_path(source).resolve().as_uri()+"?mode=ro"
            with closing(sqlite3.connect(uri,uri=True)) as conn:
                conn.execute("PRAGMA query_only=ON")
                conn.set_progress_handler(lambda: int(time.monotonic()-start>config.QUERY_TIMEOUT_MS/1000),1000)
                rows=conn.execute(candidate.sql,candidate.params).fetchmany(plan.limit+1)
        elif config.mysql(source):
            from .mysql_reader import query
            rows=query(source,candidate,plan.limit+1)
        else:
            import psycopg
            import re
            if not config.SOURCES[source]: raise ReaderUnavailable("reader not configured")
            # DSN is deployment configuration, never derived from user inputs.
            with psycopg.connect(config.SOURCES[source],connect_timeout=3) as conn:
                with conn.cursor() as cur:
                    cur.execute("SET TRANSACTION READ ONLY")
                    cur.execute("SET LOCAL search_path = pg_catalog")
                    cur.execute("SET LOCAL statement_timeout = '5000ms'")
                    cur.execute("SELECT current_user")
                    if cur.fetchone()[0]!=source+"_reader": raise PolicyError("reader role mismatch")
                    query=re.sub(r":([a-zA-Z_][a-zA-Z0-9_]*)",r"%(\1)s",candidate.sql)
                    bound=dict(candidate.params)
                    bound["start_date"]=date.fromisoformat(bound["start_date"])
                    bound["end_date"]=date.fromisoformat(bound["end_date"])
                    cur.execute(query,bound)
                    rows=cur.fetchmany(plan.limit+1)
        if plan.per_group:
            # Two bounded categorical dimensions have at most 20 combinations.
            # Fail closed if a dataset violates that assumption.
            from itertools import groupby, islice
            if len(rows)>200:
                raise QueryError("group cardinality exceeded")
            rows=[r for _,group in groupby(rows,key=lambda r:r[0]) for r in islice(group,plan.per_group)]
        return rows,int((time.monotonic()-start)*1000)
    except (PolicyError,QueryError): raise
    except Exception as exc:
        if getattr(exc,"sqlstate",None)=="57014" or getattr(exc,"sqlite_errorcode",None)==sqlite3.SQLITE_INTERRUPT:
            raise QueryTimeout("query timeout") from exc
        if (not local and not config.mysql(source) and isinstance(exc,psycopg.OperationalError)) or getattr(exc,"sqlite_errorcode",None)==sqlite3.SQLITE_CANTOPEN:
            raise ReaderUnavailable("reader unavailable") from exc
        raise QueryError("query execution failed") from exc

def result_envelope(run_id,plan,candidate,rows,duration,snapshot,version, *, question="", trace_id=None,spec=None):
    columns=[{"key":d,"type":"string","label":DIMENSIONS[d]} for d in plan.dimensions]
    metrics=[{"id":m,"label":METRICS[m]["label"],"unit":METRICS[m]["unit"],"definition":METRICS[m]["definition"]} for m in plan.metric_ids]
    notes={m["id"]:m["note"] for m in (spec or {}).get("metrics",[]) if m.get("note")}
    for metric in metrics:
        if metric["id"] in notes:
            metric["note"]=notes[metric["id"]]
    columns += [{"key":m["id"],"type":"decimal" if "CNY" in m["unit"] else "integer","label":m["label"],"unit":m["unit"]} for m in metrics]
    data=[]
    truncated=not plan.position and len(rows)>plan.limit
    for row in rows[:plan.limit]:
        items=[]
        for val,col in zip(row,columns):
            if val is None: items.append(None)
            elif col["type"]=="decimal": items.append(str(Decimal(str(val)).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)))
            elif col["type"]=="integer": items.append(int(val))
            else: items.append(str(val)[:256])
        data.append(items)
    chart={"type":"table"}
    if not plan.dimensions: chart={"type":"metric"}
    elif len(plan.dimensions)==1 and len({m["unit"] for m in metrics})==1:
        chart={"type":"line" if plan.dimensions[0] in ("day","week","month") else "bar","x":plan.dimensions[0],"y":plan.metric_ids}
    summary=summarize(plan, data, truncated)
    result={"run_id":run_id,"snapshot_id":snapshot,"semantic_version":version,"metrics":metrics,
     "date_range":plan.date_range.model_dump(mode="json"),"columns":columns,"rows":data,"chart":chart,
     "summary":summary,"scope":scope_text(plan,question),"query":{"sql":candidate.sql,"params":candidate.params,"duration_ms":duration},
     "row_count":len(data),"truncated":truncated,"filters":[f.model_dump() for f in plan.filters]}
    if trace_id:
        result["trace_id"] = trace_id
    while len(json.dumps(result,ensure_ascii=False).encode())>256*1024 and data:
        data.pop()
        result.update(row_count=len(data),truncated=True,summary=summarize(plan,data,True))
    if len(json.dumps(result,ensure_ascii=False).encode())>256*1024:
        raise QueryError("metadata exceeds result budget")
    return result  # The persisted envelope never exceeds the JSON budget.
