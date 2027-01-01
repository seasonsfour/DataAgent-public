"""Run recovery checks against a new loopback-only Compose project. Never target an existing stack."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time
from uuid import uuid4
import httpx
from smoke import check_api, require

ROOT = Path(__file__).resolve().parents[1]


def wait_for(fn, timeout=75):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            value = fn()
            if value:
                return value
        except httpx.TransportError:
            pass
        time.sleep(.2)
    raise RuntimeError("Timed out waiting for " + fn.__name__)


def verify(compose, origin, password, passed):
    base = origin + "/api/v1"
    scope = base + "/workspaces/workspace-a"
    client = httpx.Client(headers={"Origin":origin}, timeout=20, trust_env=False)
    def ready():
        return client.get(base + "/health/ready").status_code == 200
    wait_for(ready)
    compose("exec","-T","worker","python","-m","app.verify_readers")
    passed("reader_roles_acl_and_canonical_queries")
    check_api(origin,password,postgres=True)
    passed("two_workspaces_browser_api_sse_idempotency")
    login = dict(email="analyst.a@demo.local",password=password)
    auth = client.post(base+"/auth/login",json=login).raise_for_status().json()
    client.headers["X-CSRF-Token"] = auth["csrf_token"]

    def submit(dataset_id="dataset-a", question="2026年6月各地区销售额倒数两名", cid=None):
        if cid is None:
            cid = client.post(scope+"/conversations",json={"dataset_id":dataset_id}).raise_for_status().json()["id"]
        path = scope+"/conversations/"+cid+"/runs"
        kwargs = dict(json={"question":question},headers={"Idempotency-Key":str(uuid4())})
        response = client.post(path,**kwargs).raise_for_status()
        run = response.json()
        require(run["trace_id"] == response.headers["X-Trace-ID"],"trace mismatch")
        replay = client.post(path,**kwargs).raise_for_status().json()
        require(replay["run_id"]==run["run_id"] and replay["trace_id"]==run["trace_id"],"duplicate")
        return scope+"/runs/"+run["run_id"]

    def state(path, expected, stage=None):
        def poll():
            row = client.get(path).raise_for_status().json()
            if row["status"]==expected and (not stage or row["stage"]==stage):
                return row
            if row["status"] in ("SUCCEEDED","FAILED","CANCELLED","REJECTED"):
                raise RuntimeError("Unexpected state "+row["status"]+" "+str(row.get("error_code")))
        return wait_for(poll)

    def task(question, cid=None):
        path=submit(question=question, cid=cid)
        state(path,"SUCCEEDED")
        return client.get(path+"/result").raise_for_status().json()

    comparison=task("对比五月和六月各渠道销售额")["analysis"]
    require(len(comparison["rows"])==3 and all(Decimal(b)-Decimal(a)==Decimal(delta)
            for _,a,b,delta,_ in comparison["rows"]),"incorrect month comparison")
    passed("postgres_two_month_comparison")
    analysis=task("深度分析六月销量")
    steps=analysis["analysis"]["steps"]
    require(2<=len(steps)<=3,"unexpected drill-down depth")
    target=analysis["rows"][0][0]
    focus=None
    for step in steps:
        require(not step["truncated"] and step["filters"]==([focus] if focus else []),"incorrect drill-down scope")
        require(sum(v for _,v in step["rows"])==target,"inconsistent drill-down")
        top=max(v for _,v in step["rows"])
        leaders=[key for key,v in step["rows"] if v==top]
        if focus is None and len(leaders)==1:
            focus=dict(field=step["columns"][0]["key"],op="eq",value=leaders[0])
            target=top
    require(bool(steps[-1]["filters"]),"no unique leader was explored")
    passed("postgres_adaptive_drill_down_reconciliation")

    # Verify the literal dates against the source, independently of the planner.
    day = task("六月一日销售额")
    week = task("6月前7天销量")
    reference = compose("exec", "-T", "analytics-postgres", "psql", "-U", "analytics",
                        "-d", "analytics", "-Atc",
                        "SELECT SUM(line_amount) FILTER (WHERE business_date = '2026-06-01'), SUM(quantity) "
                        "FROM demo_a.v_paid_order_items WHERE business_date BETWEEN '2026-06-01' AND '2026-06-07'")
    gmv, units = reference.strip().split("|")
    require(Decimal(day["rows"][0][0]) == Decimal(gmv) and week["rows"][0][0] == int(units),
            "date qualifier lost in execution")
    passed("postgres_precise_chinese_dates")

    cid = client.post(scope+"/conversations", json={"dataset_id":"dataset-a"}).raise_for_status().json()["id"]
    path = submit(question="六月华东线下销售额和上个月比", cid=cid)
    state(path, "NEEDS_CLARIFICATION")
    require(client.get(path+"/result").status_code == 409, "ambiguous channel yielded a result")
    result = task("门店", cid)
    baseline, = result["analysis"]["steps"]
    require(result["date_range"]["start"] == "2026-06-01" and baseline["date_range"]["start"] == "2026-05-01"
            and baseline["filters"] == result["filters"]
            and {f["field"]:f["value"] for f in result["filters"]} == {"region":"华东","channel":"门店"},
            "lost comparison scope after clarification")
    passed("postgres_comparison_after_channel_clarification")

    client.close()
    client = httpx.Client(headers={"Origin":origin}, timeout=20, trust_env=False)
    login = dict(email="admin.a@demo.local",password=password)
    auth = client.post(base+"/auth/login",json=login).raise_for_status().json()
    client.headers["X-CSRF-Token"] = auth["csrf_token"]

    def lock_table(seconds):
        compose("exec","-T","-d","analytics-postgres","psql","-U","analytics","-d","analytics","-c",
                f"BEGIN; LOCK TABLE demo_a.orders IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep({seconds}); ROLLBACK;")
        def locked():
            result = compose("exec","-T","analytics-postgres","psql","-U","analytics","-d","analytics","-Atc",
                             "SELECT count(*) FROM pg_locks WHERE relation='demo_a.orders'::regclass AND mode='AccessExclusiveLock' AND granted")
            return result.strip()=="1"
        wait_for(locked,4)

    # The additional reader and these synthetic views exist only in the throwaway project.
    compose("exec","-T","analytics-postgres","psql","-X","-v","ON_ERROR_STOP=1","-U","analytics","-d","analytics",
            stdin=r"""\getenv pw QA_READER_PASSWORD
CREATE ROLE ext_qa_reader LOGIN NOSUPERUSER NOINHERIT PASSWORD :'pw';
ALTER ROLE ext_qa_reader SET default_transaction_read_only=on;
ALTER ROLE ext_qa_reader SET statement_timeout='5s';
ALTER ROLE ext_qa_reader SET search_path=pg_catalog;
CREATE SCHEMA ext_qa;
CREATE VIEW ext_qa.v_paid_order_items AS SELECT * FROM demo_a.v_paid_order_items;
CREATE VIEW ext_qa.v_completed_refunds AS SELECT * FROM demo_a.v_completed_refunds;
GRANT USAGE ON SCHEMA ext_qa TO ext_qa_reader;
GRANT SELECT ON ext_qa.v_paid_order_items,ext_qa.v_completed_refunds TO ext_qa_reader;
""")
    compose("exec","-T","worker","python","-m","app.sources","ext_qa","--name","QA","--snapshot","fixture-v1")
    source = scope+"/admin/sources/ds-ext_qa"
    require(client.get(scope+"/datasets/ds-ext_qa/semantic").status_code==404,"pending source exposed")
    client.patch(source,json={"decision":"approved"}).raise_for_status()
    trial = submit("ds-ext_qa")
    state(trial,"SUCCEEDED")
    require(client.get(trial+"/result").json()["row_count"]==2,"wrong external result")
    client.patch(source,json={"decision":"rejected"}).raise_for_status()
    require(client.get(trial+"/result").status_code==404,"disabled source result exposed")
    passed("synthetic_reader_registration_approval_query_revocation")

    brief=client.post(scope+"/briefs",json=dict(dataset_id="dataset-a",cadence="weekly",
                      dimension="region",repeat=True)).raise_for_status().json()
    run_path=scope+"/runs/"+brief["run_id"]
    state(run_path,"SUCCEEDED")
    reviewed=client.get(run_path+"/result").raise_for_status().json()
    require(len(reviewed["metrics"])==2 and len(reviewed["rows"])==4,"brief aggregation")
    require(client.get(scope+"/reports").json()[0]["run_id"]==brief["run_id"],"missing report")
    sub=client.get(scope+"/briefs").raise_for_status().json()[0]
    client.delete(scope+"/briefs/"+sub["id"]).raise_for_status()
    passed("dual_fact_brief_subscription_and_result")

    compose("stop","worker")
    path = submit()
    state(path,"QUEUED")
    client.post(path+"/cancel").raise_for_status()
    state(path,"CANCELLED")
    require(client.get(path+"/result").status_code==409,"cancelled result leaked")
    compose("start","worker")
    passed("queued_cancel_with_worker_offline")

    lock_table(9)
    path = submit()
    state(path,"RUNNING","execute")
    compose("kill","-s","SIGKILL","worker")
    compose("start","worker")
    row = state(path,"SUCCEEDED")
    require(row["attempt"]==2,"expected one retry")
    events = client.get(path+"/events").raise_for_status().text
    require(events.count("event: terminal")==1 and events.count("event: retry")==1,"terminal count")
    require('"stage": "resume"' in events,"worker did not resume the validated plan")
    require(all(json.loads(line[6:])["trace_id"]==row["trace_id"] for line in events.splitlines()
                if line.startswith("data: ")),"SSE trace")
    result = client.get(path+"/result").json()
    require(result["row_count"]==2 and result["trace_id"]==row["trace_id"],"result trace or count")
    passed("sigkill_running_worker_lease_retry_once_single_terminal")

    lock_table(4)
    path = submit()
    state(path,"RUNNING","execute")
    client.post(path+"/cancel").raise_for_status()
    state(path,"CANCELLED")
    require(client.get(path+"/result").status_code==409,"cancel lost")
    passed("cancel_during_execution_no_result")

    lock_table(8)
    path = submit()
    require(state(path,"FAILED")["error_code"]=="SQL_TIMEOUT","timeout code")
    passed("postgres_statement_timeout")
    compose("stop","analytics-postgres")
    path = submit()
    require(state(path,"FAILED")["error_code"]=="READER_UNAVAILABLE","database error")
    compose("start","analytics-postgres")
    compose("up","-d","--no-build","--wait","analytics-postgres")
    state(submit(),"SUCCEEDED")
    passed("analytics_db_outage_and_recovery")

    compose("stop","redis")
    require(client.get(base+"/health/ready").status_code==503,"redis readiness")
    require(client.post(base+"/auth/login",json=login).status_code==503,"rate limiter fail closed")
    path = submit()
    state(path,"QUEUED")
    compose("start","redis")
    wait_for(ready)
    state(path,"SUCCEEDED")
    passed("redis_unavailable_durable_submit_and_redelivery")
    alerts = client.get(scope+"/admin/audit?alerts=true").raise_for_status().json()
    require({"BROKER_UNAVAILABLE","SQL_TIMEOUT","READER_UNAVAILABLE","LEASE_EXPIRED"} <= {a["code"] for a in alerts},"missing alert")
    passed("scoped_alerts")
    for i in range(11):
        res = client.post(base+"/auth/login",json=dict(login,password="intentionally-invalid"))
        if res.status_code==429:
            break
        require(res.status_code==401,"unexpected login response")
    require(res.status_code==429,"missing login limit")
    compose("restart","api")
    wait_for(ready)
    require(client.post(base+"/auth/login",json=login,headers={"X-Real-IP":"192.0.2.21"}).status_code==429,
            "login window lost")
    passed("redis_limit_survives_api_restart")
    client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--soak-seconds",type=int,default=0)
    mode.add_argument("--live-five",action="store_true",help="One five-user DeepSeek round, billable")
    parser.add_argument("--output",type=Path,default=ROOT/"evals"/"stack-report.json")
    args = parser.parse_args()
    if args.soak_seconds<0 or args.soak_seconds>86400:
        parser.error("Expected 1..86400 seconds")
    if (args.soak_seconds or args.live_five) and args.output.name=="stack-report.json":
        parser.error("Choose a separate --output for load checks")
    project = "daqa"+uuid4().hex[:12]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port = str(sock.getsockname()[1])
    origin = "http://127.0.0.1:"+port
    env = {**os.environ,"APP_ORIGIN":origin,"DATAAGENT_PORT":port,"SECURE_COOKIE":"false","LLM_PROVIDER":"mock",
           "LLM_API_KEY":"","LLM_BASE_URL":"","LLM_MODEL":""}
    for key in ("APP_DB_PASSWORD","ANALYTICS_DB_PASSWORD","DEMO_A_READER_PASSWORD","DEMO_B_READER_PASSWORD",
                "JWT_SIGNING_KEY","DEMO_PASSWORD","QA_READER_PASSWORD"):
        env[key] = secrets.token_hex(32)
    env["EXTRA_READERS_JSON"] = "{}"
    if not (args.live_five or args.soak_seconds):
        env["EXTRA_READERS_JSON"]=json.dumps({"ext_qa":{"workspace":"workspace-a",
            "dsn":"postgresql://ext_qa_reader:"+env["QA_READER_PASSWORD"]+"@analytics-postgres:5432/analytics"}})
    report = dict(created_at=datetime.now(timezone.utc).isoformat(),mode="Docker Compose / PostgreSQL / Redis / Celery / mock",
                  checks=[],complete=False)
    if args.live_five:
        from dotenv import dotenv_values
        settings=dotenv_values(ROOT/".env",interpolate=False)
        if settings.get("LLM_BASE_URL","").rstrip("/") not in ("https://api.deepseek.com","https://api.deepseek.com/v1") or not settings.get("LLM_API_KEY"):
            parser.error("Official DeepSeek settings required")
        env.update({k:v for k,v in settings.items() if k.startswith("LLM_") and v})
        env["LLM_DAILY_BUDGET_USD"]=str(min(.01,float(env["LLM_DAILY_BUDGET_USD"])))
        report["mode"]=report["mode"].replace("mock",env["LLM_MODEL"])
    def passed(name):
        print("PASS",name,flush=True)
        report["checks"].append(name)

    with tempfile.TemporaryDirectory() as tmp:
        override = Path(tmp)/"images.json"
        services={n:{"image":"dataagent-"+n+":latest"} for n in
                  ("migration","api","worker","reconciler","nginx")}
        for db in ("analytics-postgres","app-postgres"):
            services[db]={"command":["postgres","-c","shared_buffers=24MB","-c","maintenance_work_mem=16MB",
                                      "-c","max_parallel_workers_per_gather=0"],"mem_limit":"320m"}
        services["analytics-postgres"]["environment"]={"QA_READER_PASSWORD":env["QA_READER_PASSWORD"]}
        override.write_text(json.dumps({"services":services}))
        def compose(*args,stdin=None):
            cmd = ["docker","compose","--env-file",os.devnull,"-p",project,"-f","compose.yaml","-f",str(override),*args]
            result = subprocess.run(cmd,cwd=ROOT,env=env,capture_output=True,text=True,encoding="utf-8",
                                    errors="replace",timeout=180,input=stdin)
            if result.returncode:
                err = result.stderr[-1000:]
                for name in env:
                    if ("PASSWORD" in name or "KEY" in name) and env[name]:
                        err = err.replace(env[name],"***")
                raise RuntimeError(args[0]+" failed "+err)
            return result.stdout
        try:
            compose("up","-d","--no-build","--wait")
            if args.soak_seconds or args.live_five:
                from stack_load import exercise
                report["load"]=exercise(compose,origin,env["DEMO_PASSWORD"],args.soak_seconds,args.live_five)
                require(report["load"]["met"],"Load targets missed")
                passed("five_users_sse_result_and_latency")
            else:
                verify(compose,origin,env["DEMO_PASSWORD"],passed)
            report["complete"]=True
        finally:
            compose("down","-v","--timeout","3")
            args.output.parent.mkdir(parents=True,exist_ok=True)
            args.output.write_text(json.dumps(report,indent=2),encoding="utf-8")


if __name__=="__main__":
    main()
