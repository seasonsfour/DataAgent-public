"""Disposable MySQL 8 fixture, isolated from host ports and live application data."""
import os,secrets,subprocess,time
from uuid import uuid4

def run(*args,stdin=None):
    return subprocess.run(["docker",*args],input=stdin,text=True,check=True,capture_output=True,
                          env=env,timeout=120).stdout

name="da-mysql-"+uuid4().hex[:10]
pw=secrets.token_hex(24)
env={**os.environ,"MYSQL_ROOT_PASSWORD":secrets.token_hex(24),"QA_READER_PASSWORD":pw}
run("run","--pull=never","--network","none","--rm","-d","--name",name,"-e","MYSQL_ROOT_PASSWORD",
    "mysql:8.4.5","--innodb-buffer-pool-size=64M","--performance-schema=OFF")
try:
    def sql(body):
        return run("exec","-i",name,"sh","-c",'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql --protocol=tcp -h127.0.0.1 -uroot',stdin=body)
    for _ in range(90):
        try:
            sql("SELECT 1;")
            break
        except subprocess.CalledProcessError: time.sleep(1)
    else: raise RuntimeError("MySQL startup timeout")
    sql(f"""CREATE DATABASE ext_qa;
    USE ext_qa;
    CREATE VIEW v_paid_order_items AS SELECT DATE('2026-06-04') business_date,1 order_id,'web' channel,
          'north' region,'food' category,3 quantity,12.34 line_amount;
    CREATE VIEW v_completed_refunds AS SELECT DATE('2026-06-04') business_date,1 refund_id,'web' channel,'north' region,1.20 refund_amount;
    CREATE USER 'ext_qa_reader'@'%' IDENTIFIED BY '{pw}';
    GRANT SELECT ON ext_qa.v_paid_order_items TO 'ext_qa_reader'@'%';
    GRANT SELECT ON ext_qa.v_completed_refunds TO 'ext_qa_reader'@'%';""")
    test="""
import os
from app import config,sources,analytics
from app.semantic import QueryPlan
config.LOCAL=False
config.READER_HOSTS={'127.0.0.1:3306'}
config.SOURCES['ext_qa']='mysql://ext_qa_reader:'+os.environ['QA_READER_PASSWORD']+'@127.0.0.1:3306/ext_qa'
if os.environ.get('DENY'):
    try: sources.probe('ext_qa')
    except analytics.PolicyError: print('PASS excess privilege rejected')
    else: raise RuntimeError('unexpected write grant')
else:
    sources.probe('ext_qa')
    for metric,dim,expected in [('paid_gmv','week',12.34),('refund_amount','month',1.2),('paid_orders','region',1),('units','category',3),('aov','day',12.34)]:
        p=QueryPlan(intent='query',metric_ids=[metric],dimensions=[dim],date_range=dict(start='2026-06-01',end_exclusive='2026-07-01'),filters=[dict(field='channel',op='eq',value='web')],order_by=[dict(field=metric,direction='desc')])
        rows,_=analytics.execute(analytics.compile_plan(p,'ext_qa'),p,'ext_qa')
        assert len(rows)==1 and float(rows[0][-1])==expected
    print('PASS MySQL 8, 5 metrics, date buckets, bind parameters, ordering')
"""
    for invalid in (False,True):
        if invalid:
            sql("GRANT CREATE ON ext_qa.* TO 'ext_qa_reader'@'%';")
            env["DENY"]="1"
        try:
            print(run("run","--rm","-i","--network","container:"+name,"-e","QA_READER_PASSWORD","-e","DENY",
                      "dataagent-worker:latest","python","-",stdin=test).strip())
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(exc.stderr[-1100:].replace(pw,"***")) from None
finally:
    run("stop","-t","4",name)
