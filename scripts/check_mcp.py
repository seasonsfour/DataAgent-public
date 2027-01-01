"""Exercise the local MCP protocol against a throwaway mock deployment."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE=Path(__file__).resolve().parent


def create_report(url,env):
    # Only the throwaway test fixture has write access. The MCP process uses read tools.
    with httpx.Client(base_url=url+"/api/v1",headers={"Origin":url},trust_env=False,timeout=30) as client:
        login=client.post("/auth/login",json={"email":env["DATAAGENT_MCP_EMAIL"],
                         "password":env["DATAAGENT_MCP_PASSWORD"]}).raise_for_status().json()
        client.headers["X-CSRF-Token"]=login["csrf_token"]
        scope="/workspaces/workspace-a"
        cid=client.post(scope+"/conversations",json={"dataset_id":"dataset-a"}).raise_for_status().json()["id"]
        run=client.post(scope+"/conversations/"+cid+"/runs",json={"question":"六月各渠道销售额"},
                        headers={"Idempotency-Key":str(uuid4())}).raise_for_status().json()["run_id"]
        client.get(scope+"/runs/"+run+"/events").raise_for_status()
        client.put(scope+"/reports/"+run,json={"title":"check-mcp"}).raise_for_status()
        return run


async def test(url):
    env={k:os.environ[k] for k in ("PATH","SYSTEMROOT","PYTHONPATH","PYTHONUTF8","TEMP","TMP") if k in os.environ}
    env.update(DATAAGENT_MCP_EMAIL="analyst.a@demo.local",DATAAGENT_MCP_PASSWORD="e2e-only-password",
               DATAAGENT_MCP_ORIGIN=url)
    run_id=create_report(url,env)
    server=StdioServerParameters(command=sys.executable,args=[str(HERE/"mcp_readonly.py")],env=env)
    async with stdio_client(server) as (rx,tx),ClientSession(rx,tx) as session:
        await session.initialize()
        tools=await session.list_tools()
        if {t.name for t in tools.tools}!={"list_reports","read_report","search_metrics"}:
            raise RuntimeError("Unexpected capability set")
        result=await session.call_tool("search_metrics",{"question":"平均每笔订单的客单价"})
        if result.isError or "aov" not in str(result.content):
            raise RuntimeError("Dictionary retrieval failed")
        reports=await session.call_tool("list_reports",{})
        report=await session.call_tool("read_report",{"run_id":run_id})
        visible=str(report.content)
        if (reports.isError or run_id not in str(reports.content) or report.isError or "rows" not in visible
                or any(key in visible for key in ("trace_id","share_id","SELECT ","params","password"))):
            raise RuntimeError("Saved report read or redaction failed")
        bad=await session.call_tool("read_report",{"run_id":"unowned"})
        if not bad.isError:
            raise RuntimeError("Unexpected report access")
        print("PASS stdio MCP tools, dictionary read, saved report read, redaction, unowned report rejection")


if __name__=="__main__":
    with subprocess.Popen([sys.executable,str(HERE/"e2e_server.py")],stdout=subprocess.PIPE,
                          stdin=subprocess.PIPE,text=True) as app:
        try:
            asyncio.run(test(app.stdout.readline().strip()))
        finally:
            app.stdin.close()
            app.wait(timeout=20)
