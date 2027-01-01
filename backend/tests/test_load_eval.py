import json
from pathlib import Path
import sys
from threading import Barrier

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "evals"))
import load_test


def test_percentiles_nearest_rank():
    assert load_test.timings([]) == {"count": 0, "p50": None, "p95": None, "max": None}
    assert load_test.timings(range(20, 0, -1)) == {"count": 20, "p50": 10, "p95": 19, "max": 20}


def test_thresholds_do_not_hide_errors():
    samples = [{"case": i + 1, "submit_ms": 1000, "end_to_end_ms": 30000}
               for i in range(load_test.USERS)]
    report = load_test.summarize(samples, 10, 1)
    assert report["passed"] and report["successful_runs_per_s"] == .5
    samples[-1]["submit_ms"] += 1
    assert not load_test.summarize(samples, 10, 1)["passed"]
    samples[-1] = {"round": 1, "user": 5, "case": 5, "submit_ms": 5,
                   "failed_step": "sse", "error": "SSE_NO_TERMINAL"}
    report = load_test.summarize(samples, 10, 1)
    assert not report["passed"] and not report["targets"]["end_to_end_ms"]["passed"]
    assert report["latencies"]["submit_ms"]["count"] == 5
    assert report["successful"] == 4 and report["failure_counts"] == {"SSE_NO_TERMINAL": 1}


def events():
    text = ": heartbeat\n\n"
    for i, stage in enumerate(["queued", "interpret", "execute", "visualize", "terminal"], 1):
        kind = stage if i in (1, 5) else "stage"
        data = {"stage": stage, "run_id": "test", "status": "SUCCEEDED", "result_available": True}
        text += f"id: {i}\nevent: {kind}\ndata: {json.dumps(data)}\n\n"
    return text


@pytest.mark.parametrize(("before", "after", "reason"), [
    ("id: 3", "id: 4", "SSE_SEQUENCE_OR_RUN"),
    ('"test"', '"other"', "SSE_SEQUENCE_OR_RUN"),
    ("execute", "guard", "SSE_MISSING_STAGE"),
    ("SUCCEEDED", "FAILED", "RUN_UNSUCCESSFUL"),
    ("event: terminal", "event: stage", "SSE_NO_TERMINAL"),
])
def test_stream_integrity(before, after, reason):
    assert load_test.consume_events(events().splitlines(), "test") == 5
    with pytest.raises(load_test.BenchmarkError, match=reason):
        load_test.consume_events(events().replace(before, after).splitlines(), "test")


def test_measure_rejects_invalid_result_and_omits_response_body():
    def respond(request):
        if request.method == "POST":
            return httpx.Response(202, json={"run_id": "test"})
        if request.url.path.endswith("/events"):
            return httpx.Response(200, text=events(), headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={"run_id": "wrong-run", "private": "PRIVATE"})

    with httpx.Client(transport=httpx.MockTransport(respond), base_url="http://test") as client:
        result = load_test.measure(client, "cid", 0, 0, Barrier(1))
    assert result["error"] == "RESULT_MISMATCH" and result["failed_step"] == "result"
    assert "PRIVATE" not in json.dumps(result)


def test_benchmark_refuses_existing_application(tmp_path):
    with pytest.raises(load_test.BenchmarkError, match="USE_STANDALONE_PROCESS"):
        load_test.run_isolated(tmp_path, 1)
