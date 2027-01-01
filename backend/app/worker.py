from celery import Celery
from celery.signals import worker_process_init
from . import config
from .models import engine
from .runs import process
celery_app=Celery("dataagent",broker=config.BROKER)
celery_app.conf.update(task_acks_late=True,task_reject_on_worker_lost=True,worker_prefetch_multiplier=1,task_ignore_result=True,broker_connection_timeout=2,broker_transport_options={"socket_connect_timeout":1,"socket_timeout":2,"max_retries":0},task_soft_time_limit=65,task_time_limit=75)
@worker_process_init.connect
def reset_pool(**kwargs): engine.dispose(close=False)
@celery_app.task(name="dataagent.process")
def process_task(run_id): process(run_id)

@celery_app.task(name="dataagent.health",soft_time_limit=120,time_limit=130)
def check_sources():
    from .sources import refresh
    refresh()
