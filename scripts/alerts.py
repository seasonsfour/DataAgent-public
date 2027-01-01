"""Optional host-side notification relay. Default rehearsal only contacts loopback."""
from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import threading
import time
from urllib.parse import urlsplit
import httpx

ROOT = Path(__file__).resolve().parents[1]
FIELDS=("id","action","workspace_id","code","trace_id","created_at")
QUERY="""SELECT json_build_object('id',id,'action',action,'workspace_id',workspace_id,
'code',code,'trace_id',trace_id,'created_at',created_at) FROM audit_logs
WHERE outcome IN ('alert','failed') AND created_at >= (now() AT TIME ZONE 'UTC') - interval '24 hours'
ORDER BY created_at,id"""


def events():
    result=subprocess.run(["docker","compose","exec","-T","app-postgres","psql","-X","-U","dataagent",
                          "-d","dataagent","-v","ON_ERROR_STOP=1","-Atc",QUERY],
                          cwd=ROOT,check=True,timeout=20,capture_output=True)
    return [json.loads(row) for row in result.stdout.splitlines() if row]


def deliver(db,url,items):
    db.execute("CREATE TABLE IF NOT EXISTS delivered(id TEXT PRIMARY KEY)")
    count=0
    with httpx.Client(timeout=4,trust_env=False,follow_redirects=False) as client:
        for item in items:
            if db.execute("SELECT 1 FROM delivered WHERE id=?",(item["id"],)).fetchone():
                continue
            payload={field:item[field] for field in FIELDS}
            for attempt in range(3):
                try:
                    client.post(url,json=payload,headers={"Idempotency-Key":item["id"]}).raise_for_status()
                    break
                except httpx.HTTPError:
                    if attempt==2:
                        raise RuntimeError("Notification delivery failed") from None
                    time.sleep(.4*(attempt+1))
            db.execute("INSERT OR IGNORE INTO delivered VALUES (?)",(item["id"],))
            db.commit()
            count+=1
    return count


def drill():
    received=[]
    class Sink(BaseHTTPRequestHandler):
        def log_message(self,*_):
            pass
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(503 if len(received)==1 else 204)
            self.end_headers()
    with HTTPServer(("127.0.0.1",0),Sink) as server:
        t=threading.Thread(target=server.serve_forever,daemon=True)
        t.start()
        url=f"http://127.0.0.1:{server.server_port}/local-test"
        db=sqlite3.connect(":memory:")
        try:
            sample=dict(id="local-1",action="run.terminal",code="SQL_TIMEOUT",trace_id="synthetic",
                        workspace_id="workspace-a",created_at="2026-01-01",question="excluded")
            if (deliver(db,url,[sample])!=1 or deliver(db,url,[sample])!=0 or len(received)!=2
                    or any(set(body)!=set(FIELDS) for body in received)):
                raise RuntimeError("Notification check failed")
            print("PASS loopback notification, retry, redaction and deduplication")
        finally:
            server.shutdown()
            t.join()
            db.close()


if __name__=="__main__":
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--send",action="store_true",help="Send the last 24 hours of pending alerts to configured HTTPS endpoint")
    parser.add_argument("--watch",action="store_true")
    args=parser.parse_args()
    if not args.send:
        drill()
    else:
        url=os.environ.get("DATAAGENT_ALERT_WEBHOOK","")
        parts=urlsplit(url)
        if parts.scheme!="https" or not parts.hostname or parts.username:
            parser.error("Set an HTTPS DATAAGENT_ALERT_WEBHOOK")
        folder=ROOT/".local"
        folder.mkdir(exist_ok=True)
        db=sqlite3.connect(folder/"notifications.db")
        try:
            while True:
                try:
                    print("Delivered",deliver(db,url,events()),flush=True)
                except (RuntimeError,subprocess.SubprocessError):
                    if not args.watch:
                        raise
                    print("Alert relay unavailable, retrying in 30 seconds",flush=True)
                if not args.watch:
                    break
                time.sleep(30)
        finally:
            db.close()
