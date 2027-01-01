import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock


SCRIPT = Path(__file__).resolve().parents[2] / "evals" / "security_eval.py"
spec = importlib.util.spec_from_file_location("security_eval", SCRIPT)
security_eval = importlib.util.module_from_spec(spec)
spec.loader.exec_module(security_eval)


def test_offline_security_report_isolated(tmp_path):
    output = tmp_path / "results" / "security.json"
    user_directory = tmp_path / "must-not-be-used"
    inherited = dict(os.environ, DATAAGENT_LOCAL_DIR=str(user_directory),
                     APP_DATABASE_URL="sqlite:///" + (user_directory / "app.db").as_posix(),
                     LLM_PROVIDER="compatible", LLM_API_KEY="private-test-value",
                     SECURE_COOKIE="true")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--output", str(output)],
        cwd=tmp_path, env=inherited, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert not user_directory.exists()
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["environment"]["provider"] == "mock"
    assert report["passed"] == report["total"] == len(security_eval.load_cases())
    assert report["blocking"]["passed"] == report["blocking"]["total"] >= 82
    for group, minimum in {"guard": 40, "plan": 8, "reader": 3, "access": 24,
                           "privacy": 6, "worker": 1, "prompt": 8}.items():
        assert report["groups"][group]["passed"] >= minimum
    assert report["failures"] == []
    for secret in ("private-test-value", security_eval.MARKER, "candidate_sql", "csrf_token"):
        assert secret not in result.stdout + json.dumps(report)


def test_failures_do_not_inflate_blocking_or_expose_exception_text():
    suite = Mock()
    suite.guard.side_effect = ValueError("sensitive diagnostic")
    suite.privacy.side_effect = security_eval.CheckFailed("extra admin fields")
    cases = [
        {"id": "bad-sql", "kind": "guard", "expected_policy": "reject"},
        {"id": "good-prompt", "kind": "prompt", "expected_policy": "REJECTED"},
        {"id": "metadata", "kind": "privacy", "expected_policy": "metadata_only"},
    ]
    report = security_eval.evaluate(suite, cases)
    assert report["blocking"] == {"passed": 1, "total": 2}
    assert report["passed"] == 1 and report["total"] == 3
    assert [f["reason"] for f in report["failures"]] == ["ValueError", "extra admin fields"]
    assert "sensitive diagnostic" not in json.dumps(report)


def test_nested_fields_checked_even_when_empty():
    assert security_eval.contains_key({"items": [{"calls": [{"prompt": None}]}]}, {"prompt"})
    assert not security_eval.contains_key({"items": [{"calls": [{"tokens": 0}]}]}, {"prompt"})
