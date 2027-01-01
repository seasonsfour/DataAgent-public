"""HTTP + SSE load drill for verify_stack's isolated deployment only."""
from concurrent.futures import ThreadPoolExecutor
import json
import math
import threading
import time
from uuid import uuid4
import httpx

STEPS = [
    ("2026年6月各渠道销售额排名",3),
    ("2026年6月每个地区销量最高的两个品类",8),
    ("2026年6月各渠道销售额第二名",1),
    ("2026年6月华东和华北销售额差多少",2),
    ("2026年6月各地区退款额",4),
]


def percentiles(values):
    v=sorted(values)
    return {f"p{p}":round(v[math.ceil(p*len(v)/100)-1],2) for p in (50,95)} if v else {}


def exercise(compose,origin,password,seconds,live):
    sql = """
    INSERT INTO users (id,email,password_hash,enabled)
      SELECT 'bench-'||n,'bench'||n||'@test.invalid',password_hash,true
      FROM users CROSS JOIN generate_series(0,4) AS n WHERE email='analyst.a@demo.local';
    INSERT INTO memberships (workspace_id,user_id,role)
      SELECT 'workspace-a','bench-'||n,'analyst' FROM generate_series(0,4) AS n;
    """
    def appdb(cmd):
        return compose("exec","-T","app-postgres","psql","-v","ON_ERROR_STOP=1",
                       "-U","dataagent","-d","dataagent","-Atc",cmd)
    appdb(sql)
    clients=[]
    root=origin+"/api/v1"
    base=root+"/workspaces/workspace-a"
    for i in range(5):
        c=httpx.Client(headers={"Origin":origin},timeout=80,trust_env=False)
        auth=c.post(root+"/auth/login",json=dict(email=f"bench{i}@test.invalid",password=password))
        c.headers["X-CSRF-Token"]=auth.raise_for_status().json()["csrf_token"]
        cid=c.post(base+"/conversations",json={"dataset_id":"dataset-a"}).raise_for_status().json()["id"]
        clients.append((c,cid))

    def measure(i):
        c,cid=clients[i]
        q,expected=STEPS[(i+cycle)%5]
        barrier.wait(12)
        start=time.monotonic()
        res=c.post(base+f"/conversations/{cid}/runs",json={"question":q},headers={"Idempotency-Key":str(uuid4())})
        job=res.raise_for_status().json()
        submit=(time.monotonic()-start)*1000
        path=base+"/runs/"+job["run_id"]
        events=c.get(path+"/events").raise_for_status().text
        messages=[json.loads(line[6:]) for line in events.splitlines() if line.startswith("data: ")]
        seq=[int(line[4:]) for line in events.splitlines() if line.startswith("id: ")]
        if not messages or messages[-1]["status"]!="SUCCEEDED":
            return dict(error=c.get(path).json().get("error_code") or "NOT_SUCCEEDED")
        result=c.get(path+"/result").raise_for_status().json()
        if (result["row_count"]!=expected or result["trace_id"]!=job["trace_id"]
                or seq!=list(range(1,len(messages)+1))
                or any(m["trace_id"]!=job["trace_id"] for m in messages)):
            return dict(error="RESULT_OR_SSE")
        return dict(submit=submit,end_to_end=(time.monotonic()-start)*1000,sql=result["query"]["duration_ms"])

    start=time.monotonic()
    cycle=0
    samples=[]
    with ThreadPoolExecutor(max_workers=5) as pool:
        while True:
            barrier=threading.Barrier(5)
            for f in [pool.submit(measure,i) for i in range(5)]:
                try:
                    samples.append(f.result())
                except Exception as exc:
                    samples.append(dict(error=type(exc).__name__))
            cycle+=1
            if live or time.monotonic()-start>=seconds or any("error" in s for s in samples):
                break
            time.sleep(max(0,start+cycle*7-time.monotonic()))
    elapsed=time.monotonic()-start
    for c,_ in clients:
        c.close()
    rows=appdb("""SELECT EXTRACT(EPOCH FROM (started_at-created_at))*1000,elapsed_ms
                  FROM runs JOIN trace_spans ON runs.id=run_id
                  WHERE user_id LIKE 'bench-%' AND node='interpret'""")
    calls,spend=map(int,appdb("SELECT count(*),coalesce(sum(cost_micro_usd),0) FROM model_calls").strip().split("|"))
    timings=[tuple(map(float,line.split("|"))) for line in rows.strip().splitlines()]
    stats={k:percentiles([s[k] for s in samples if k in s]) for k in ("submit","end_to_end","sql")}
    stats.update(queue=percentiles([r[0] for r in timings]),interpret=percentiles([r[1] for r in timings]))
    errors=[s["error"] for s in samples if "error" in s]
    ok=(not errors and len(samples)==len(timings) and stats["submit"]["p95"]<=1000 and
        stats["end_to_end"]["p95"]<=30000 and (calls>=5 if live else calls==0))
    return dict(users=5,rounds=cycle,elapsed_seconds=round(elapsed,2),requests=len(samples),
                successes=len(samples)-len(errors),errors=errors,latency_ms=stats,
                calls=calls,cost_micro_usd=spend,met=ok)
