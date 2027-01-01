"""Optional local stdio connector. Credentials stay in the connector environment."""
import os, logging
from urllib.parse import quote, urlsplit
import httpx
from mcp.server.fastmcp import FastMCP

server=FastMCP("DataAgent local reports")
logging.getLogger("httpx").setLevel(logging.WARNING)
origin=os.environ.get("DATAAGENT_MCP_ORIGIN","http://localhost:8080").rstrip("/")
parts=urlsplit(origin)
if (parts.scheme!="http" or parts.hostname not in ("localhost","127.0.0.1")
        or parts.username or parts.path or parts.fragment or parts.query):
    raise RuntimeError("Expected the local HTTP deployment")
wid=os.environ.get("DATAAGENT_MCP_WORKSPACE","workspace-a")
did=os.environ.get("DATAAGENT_MCP_DATASET","dataset-a")
base="/api/v1/workspaces/"+quote(wid,safe="")
client=httpx.Client(base_url=origin,headers={"Origin":origin},trust_env=False,timeout=10)


def read(path,**params):
    response=client.get(base+path,params=params)
    if response.status_code==401:
        auth=client.post("/api/v1/auth/login",json={"email":os.environ["DATAAGENT_MCP_EMAIL"],
                                                    "password":os.environ["DATAAGENT_MCP_PASSWORD"]})
        if auth.status_code!=200:
            raise ValueError("本地会话不可用，请检查专用账号配置。")
        response=client.get(base+path,params=params)
    if response.status_code!=200:
        raise ValueError("未获得读取权限，或资源已失效。")
    return response.json()


@server.tool()
def search_metrics(question:str)->dict:
    """Search the configured workspace's authorized metric definitions."""
    return read("/datasets/"+quote(did,safe="")+"/search",q=question)


@server.tool()
def list_reports()->list[dict]:
    """List the current account's first 30 saved reports without their sharing keys."""
    return [{k:r[k] for k in ("title","created_at","run_id")} for r in read("/reports") if r["dataset_id"]==did]


@server.tool()
def read_report(run_id:str)->dict:
    """Read the visible rows of a saved report. No SQL, messages or credentials."""
    if not any(r["run_id"]==run_id for r in list_reports()):
        raise ValueError("请选择当前账号已收藏的报告。")
    result=read("/runs/"+quote(run_id,safe="")+"/result")
    return {k:result[k] for k in ("columns","rows","scope","truncated","summary","semantic_version")}


if __name__=="__main__":
    server.run(transport="stdio")
