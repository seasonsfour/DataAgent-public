import os,sys,tempfile
import pytest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
_tmp=tempfile.TemporaryDirectory()
os.environ["DATAAGENT_LOCAL_DIR"] = _tmp.name
os.environ["APP_DATABASE_URL"]="sqlite:///"+str(Path(_tmp.name)/"test.db").replace("\\","/")
os.environ["JWT_SIGNING_KEY"]="test-only-secret-key-at-least-32-bytes"
os.environ["DEMO_PASSWORD"]="123456"
os.environ["REDIS_BROKER_URL"]=""
os.environ["LLM_PROVIDER"]="mock"


@pytest.fixture
def deepseek_env(monkeypatch):
    for key,value in {
        "LLM_PROVIDER":"compatible", "LLM_BASE_URL":"https://api.deepseek.com/",
        "LLM_MODEL":"deepseek-flash", "LLM_API_KEY":"fake-test-token",
        "LLM_INPUT_USD_PER_MILLION":"0.30", "LLM_OUTPUT_USD_PER_MILLION":"1.20",
        "LLM_DAILY_BUDGET_USD":"0.10",
    }.items():
        monkeypatch.setenv(key, value)

def pytest_sessionstart(session):
    from app.seed import main
    main()


def pytest_sessionfinish(session, exitstatus):
    from app.models import engine
    from app.runs import pool
    pool.shutdown(wait=True)
    engine.dispose()
    _tmp.cleanup()
