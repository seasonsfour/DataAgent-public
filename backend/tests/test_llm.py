import pytest
from app.llm import settings,ProviderUnavailable,estimate
from decimal import Decimal
def test_mock_default(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER",raising=False)
    assert settings() is None
def test_external_without_budget_rejected(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER","compatible")
    for key in ["LLM_BASE_URL","LLM_API_KEY","LLM_MODEL","LLM_DAILY_BUDGET_USD"]:monkeypatch.delenv(key,raising=False)
    with pytest.raises(ProviderUnavailable): settings()
def test_cost_rounds_up():
    assert estimate({"input_rate":Decimal("0.5"),"output_rate":Decimal("1.25")},1,1)==2


@pytest.mark.parametrize("status,expected", [
    (401, "MODEL_AUTH"), (402, "MODEL_BALANCE"), (429, "MODEL_RATE_LIMIT"),
    (500, "MODEL_UNAVAILABLE"), (None, "MODEL_TIMEOUT"),
])
def test_deepseek_error_codes(deepseek_env, monkeypatch, status, expected):
    import httpx
    from app import llm
    monkeypatch.setattr(llm, "reserve", lambda *args: ("call", 15))
    monkeypatch.setattr(llm, "settle", lambda *args: None)

    def failed(url, **kwargs):
        if status is None:
            raise httpx.ReadTimeout("fake-test-token")
        return httpx.Response(status, request=httpx.Request("POST", url), text="fake-test-token")

    monkeypatch.setattr(httpx, "post", failed)
    with pytest.raises(ProviderUnavailable) as error:
        llm.interpret_plan("run", 1, {"question": "2026年5月销售额", "previous": None, "pending": None})
    assert str(error.value) == expected


def test_empty_key_stops_before_call(deepseek_env,monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "  ")
    with pytest.raises(ProviderUnavailable):
        settings()


@pytest.mark.parametrize("base,deepseek", [
    ("https://api.deepseek.com/", True),
    ("https://api.deepseek.com/v1", True),
    ("https://example.invalid/v1", False),
])
def test_planner_request_and_empty_response_retry(monkeypatch,deepseek_env,base,deepseek):
    from app import llm
    import httpx
    import json

    monkeypatch.setenv("LLM_BASE_URL",base)
    requests, settled = [], []
    monkeypatch.setattr(llm, "reserve", lambda *args: (len(requests)+1, 15))
    monkeypatch.setattr(llm, "settle", lambda *args: settled.append(args))
    def fake_post(url, **kwargs):
        assert url == base.rstrip("/") + "/chat/completions"
        assert kwargs["headers"]["Authorization"] == "Bearer fake-test-token"
        payload = kwargs["json"]
        assert "fake-test-token" not in json.dumps(payload)
        assert payload["model"] == "deepseek-flash"
        assert payload["response_format"] == {"type":"json_object"}
        if deepseek:
            assert payload["thinking"] == {"type":"disabled"}
        else:
            assert "thinking" not in payload
        requests.append(payload)
        content = "    " if len(requests)==1 else json.dumps({
            "intent":"query","metric_ids":["paid_gmv"],
            "date_range":{"start":"2026-05-01","end_exclusive":"2026-06-01"},
        })
        return httpx.Response(200,request=httpx.Request("POST", url),json={
            "choices":[{"message":{"content":content}}],
            "usage":{"prompt_tokens":100,"completion_tokens":50},
        })
    monkeypatch.setattr(llm.httpx, "post", fake_post)
    plan = llm.interpret_plan("run",1,{"question":"2026年5月销售额","previous":None,"pending":None})
    assert plan.metric_ids == ["paid_gmv"]
    assert len(requests) == len(settled) == 2
    assert settings()["budget"] == 100000
    assert estimate(settings(),100,50) == 90
