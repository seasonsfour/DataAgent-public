"""Reuse the deployment probe against the actual ASGI routes without network access."""
from io import BytesIO
import json
from pathlib import Path
import sys
from urllib.request import Request

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import smoke


@pytest.fixture
def deployment(monkeypatch):
    origin = "http://localhost:8000"
    with TestClient(app, base_url=origin) as client:
        class LocalTransport:
            def open(self, request, timeout):
                if isinstance(request, str):
                    request = Request(request)
                response = client.request(request.get_method(), request.full_url,
                                          headers=dict(request.header_items()), content=request.data)
                stream = BytesIO(response.content)
                stream.status = response.status_code
                return stream

        monkeypatch.setattr(smoke, "build_opener", lambda *_: LocalTransport())
        yield origin


def test_deployment_scenario(deployment):
    smoke.check_api(deployment, "123456")


def test_deepseek_deployment(deployment, deepseek_env, monkeypatch, capsys):
    calls = []

    def reply(url, **kwargs):
        calls.append(url)
        plan = {
            "intent": "query", "metric_ids": ["paid_gmv"], "dimensions": ["channel"],
            "date_range": {"start": "2026-04-01", "end_exclusive": "2026-07-01"},
            "filters": [{"field": "region", "op": "eq", "value": "华东"}],
            "order_by": [{"field": "paid_gmv", "direction": "desc"}],
        }
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "choices": [{"message": {"content": json.dumps(plan)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
        })

    monkeypatch.setattr(httpx, "post", reply)
    smoke.check_api(deployment, "123456", deepseek_model="deepseek-flash")
    assert calls == ["https://api.deepseek.com/chat/completions"]
    output = capsys.readouterr().out
    assert "DeepSeek OK | model=deepseek-flash | tokens=150 | estimated_usd=0.000090" in output
    assert "fake-test-token" not in output


def test_deepseek_rejects_mock():
    with pytest.raises(RuntimeError, match="Wrong provider"):
        smoke.verify_deepseek_result({"run_id": "id"}, [{"run_id": "id", "provider": "mock-v1"}],
                                     "deepseek-flash", False)


def test_deepseek_bad_credentials(deployment, deepseek_env, monkeypatch):
    def denied(url, **kwargs):
        return httpx.Response(401, request=httpx.Request("POST", url), text="fake-test-token")

    monkeypatch.setattr(httpx, "post", denied)
    with pytest.raises(RuntimeError, match="FAILED MODEL_AUTH") as error:
        smoke.check_api(deployment, "123456", deepseek_model="deepseek-flash")
    assert "fake-test-token" not in str(error.value)
