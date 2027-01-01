"""Optional load test; use only against your own local/demo deployment.
pip install locust; locust -f evals/locustfile.py --host http://localhost:8080
"""
import os,time
from uuid import uuid4
from locust import HttpUser,task,between
class Analyst(HttpUser):
    wait_time=between(6,10)
    def on_start(self):
        origin=os.getenv("LOAD_TEST_ORIGIN","http://localhost:8080")
        self.headers={"Origin":origin}
        r=self.client.post("/api/v1/auth/login",json={"email":os.getenv("LOAD_TEST_EMAIL","analyst.a@demo.local"),"password":os.environ["LOAD_TEST_PASSWORD"]},headers=self.headers)
        r.raise_for_status();self.headers["X-CSRF-Token"]=r.json()["csrf_token"]
        self.workspace=r.json()["memberships"][0]["workspace_id"]
        self.base="/api/v1/workspaces/"+self.workspace
        d=self.client.get(self.base+"/datasets").json()[0]["id"]
        c=self.client.post(self.base+"/conversations",json={"dataset_id":d,"title":"load test"},headers=self.headers)
        c.raise_for_status();self.cid=c.json()["id"]
    @task
    def submit_and_wait(self):
        r=self.client.post(self.base+"/conversations/"+self.cid+"/runs",json={"question":"2026年6月各渠道销售额排名"},headers={**self.headers,"Idempotency-Key":str(uuid4())},name="submit run")
        if r.status_code!=202:return
        rid=r.json()["run_id"]
        end=time.monotonic()+65
        while time.monotonic()<end:
            status=self.client.get(self.base+"/runs/"+rid,name="poll run").json()["status"]
            if status=="SUCCEEDED":self.client.get(self.base+"/runs/"+rid+"/result",name="get result");return
            if status in ("FAILED","REJECTED","NEEDS_CLARIFICATION","CANCELLED"):return
            time.sleep(.5)

