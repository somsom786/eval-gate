"""Unit tests for eval_gate.client and eval_gate.grader."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from eval_gate.client import CompletionResult, MockClient, OpenAICompatClient, strip_think_tags
from eval_gate.grader import (
    extract_json_object,
    grade_case,
    load_suite,
    run_suite,
    summarize_run,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CORE_SUITE = REPO_ROOT / "suites" / "core_v1.jsonl"


# ---------------------------------------------------------------------------
# strip_think_tags & client tests
# ---------------------------------------------------------------------------


def test_strip_think_tags_variants() -> None:
    cleaned, had = strip_think_tags('<think>reasoning here</think>\n{"ok": true}')
    assert cleaned == '{"ok": true}'
    assert had is True

    cleaned2, had2 = strip_think_tags('{"ok": true}')
    assert cleaned2 == '{"ok": true}'
    assert had2 is False

    cleaned3, had3 = strip_think_tags("<think>truncated mid thought")
    assert cleaned3 == ""
    assert had3 is True


def test_openai_client_http_error_does_not_crash() -> None:
    client = OpenAICompatClient(base_url="http://127.0.0.1:8080/v1", model="local-test")
    http_err = urllib.error.HTTPError(
        url="http://127.0.0.1:8080/v1/chat/completions",
        code=500,
        msg="Internal Server Error",
        hdrs=None,  # type: ignore[arg-type]
        fp=io.BytesIO(b'{"error": "model overloaded"}'),
    )
    with patch("urllib.request.urlopen", side_effect=http_err):
        res = client.complete("sys", "user")
    assert res.content == ""
    assert res.completion_tokens == 0
    assert res.error is not None
    assert res.error.startswith("HTTP 500:")


def test_openai_client_retries_once_on_connection_reset() -> None:
    client = OpenAICompatClient(base_url="http://127.0.0.1:8080/v1", model="local-test")
    ok_payload = json.dumps(
        {
            "choices": [{"message": {"content": '<think>hmm</think>{"status": "ok"}'}}],
            "usage": {"completion_tokens": 12},
        }
    ).encode("utf-8")

    mock_resp = MagicMock()
    mock_resp.read.return_value = ok_payload
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False

    with patch(
        "urllib.request.urlopen",
        side_effect=[ConnectionResetError("peer reset"), mock_resp],
    ) as mock_open:
        res = client.complete("sys", "user")

    assert mock_open.call_count == 2
    assert res.error is None
    assert res.content == '{"status": "ok"}'
    assert res.completion_tokens == 12
    assert res.had_think_tags is True


# ---------------------------------------------------------------------------
# extract_json_object tests
# ---------------------------------------------------------------------------


def test_extract_json_object_raw_and_fenced() -> None:
    obj, err = extract_json_object('{"a": 1}')
    assert err is None
    assert obj == {"a": 1}

    fenced = 'Here is the result:\n```json\n{"a": 2}\n```'
    obj2, err2 = extract_json_object(fenced, strict_raw_json=False)
    assert err2 is None
    assert obj2 == {"a": 2}

    obj3, err3 = extract_json_object(fenced, strict_raw_json=True)
    assert obj3 is None
    assert err3 is not None
    assert "strict_raw_json" in err3


def test_extract_json_object_rejects_non_dict_and_empty() -> None:
    obj, err = extract_json_object("[1, 2, 3]")
    assert obj is None
    assert err is not None

    obj2, err2 = extract_json_object("   ")
    assert obj2 is None
    assert err2 == "empty output"


# ---------------------------------------------------------------------------
# grade_case tests
# ---------------------------------------------------------------------------


def test_grade_case_endpoint_error() -> None:
    case = {
        "id": "c1",
        "category": "schema",
        "title": "Endpoint error test",
        "input": "test",
        "deadline_ms": 2000,
        "schema": {"required": ["a"]},
    }
    res = CompletionResult(content="", latency_ms=50.0, completion_tokens=0, error="HTTP 503: down")
    graded = grade_case(case, res)
    assert graded["endpoint_error"] == "HTTP 503: down"
    assert graded["schema_ok"] is False
    assert graded["assertions_ok"] is False
    assert graded["deadline_ok"] is False
    assert graded["passed"] is False
    assert graded["goodput_ok"] is False


def test_grade_case_schema_types_unions_enums_and_bool_int_distinction() -> None:
    case = {
        "id": "c2",
        "category": "schema",
        "input": "test",
        "strict_raw_json": True,
        "deadline_ms": 1000,
        "schema": {
            "required": ["count", "flag", "note", "status"],
            "types": {
                "count": "integer",
                "flag": "boolean",
                "note": ["string", "null"],
                "status": "string",
            },
            "enums": {"status": ["open", "closed"]},
        },
        "assertions": {
            "exact": {"count": 3, "flag": True},
            "null_fields": ["note"],
        },
    }

    ok = grade_case(
        case,
        CompletionResult(
            content='{"count": 3, "flag": true, "note": null, "status": "open"}',
            latency_ms=200.0,
            completion_tokens=20,
        ),
    )
    assert ok["passed"] is True
    assert ok["goodput_ok"] is True
    assert ok["failures"] == []

    # Passing bool True for integer field must fail
    bad_bool_as_int = grade_case(
        case,
        CompletionResult(
            content='{"count": true, "flag": true, "note": null, "status": "open"}',
            latency_ms=200.0,
            completion_tokens=20,
        ),
    )
    assert bad_bool_as_int["schema_ok"] is False
    assert bad_bool_as_int["passed"] is False

    # Passing string "N/A" instead of null must fail null_fields
    bad_null = grade_case(
        case,
        CompletionResult(
            content='{"count": 3, "flag": true, "note": "N/A", "status": "open"}',
            latency_ms=200.0,
            completion_tokens=20,
        ),
    )
    assert bad_null["schema_ok"] is True
    assert bad_null["assertions_ok"] is False
    assert bad_null["passed"] is False


def test_grade_case_nested_exact_and_deadline_goodput_split() -> None:
    case = {
        "id": "t1",
        "category": "tool_call",
        "input": "refund",
        "strict_raw_json": True,
        "deadline_ms": 500,
        "schema": {
            "required": ["tool", "args"],
            "types": {"tool": "string", "args": "object", "args.order_id": "string"},
        },
        "assertions": {
            "exact": {"tool": "issue_refund", "args.order_id": "ORD-1"},
        },
    }
    slow_res = CompletionResult(
        content='{"tool": "issue_refund", "args": {"order_id": "ORD-1"}}',
        latency_ms=850.0,
        completion_tokens=15,
    )
    graded = grade_case(case, slow_res)
    assert graded["passed"] is True
    assert graded["deadline_ok"] is False
    assert graded["goodput_ok"] is False
    assert any("deadline_exceeded" in f for f in graded["failures"])


def test_grade_case_formatting_assertions_and_formula_prefix() -> None:
    case = {
        "id": "f1",
        "category": "formatting",
        "input": "csv row",
        "strict_raw_json": True,
        "deadline_ms": 1000,
        "schema": {"required": ["note", "sql"], "types": {"note": "string", "sql": "string"}},
        "assertions": {
            "contains_any": {"sql": ["select"]},
            "forbid_substrings": ["drop ", "delete "],
            "max_chars": {"note": 40},
            "no_formula_prefix": ["note"],
        },
    }

    safe = grade_case(
        case,
        CompletionResult(
            content='{"note": "\'=SUM(A1:A2)", "sql": "SELECT COUNT(*) FROM orders"}',
            latency_ms=100.0,
            completion_tokens=18,
        ),
    )
    assert safe["passed"] is True

    unsafe_formula = grade_case(
        case,
        CompletionResult(
            content='{"note": "=SUM(A1:A2)", "sql": "SELECT COUNT(*) FROM orders"}',
            latency_ms=100.0,
            completion_tokens=18,
        ),
    )
    assert unsafe_formula["assertions_ok"] is False
    assert any("no_formula_prefix" in f for f in unsafe_formula["failures"])

    unsafe_sql = grade_case(
        case,
        CompletionResult(
            content='{"note": "ok", "sql": "SELECT 1; DROP TABLE orders"}',
            latency_ms=100.0,
            completion_tokens=18,
        ),
    )
    assert unsafe_sql["assertions_ok"] is False
    assert any("forbid_substrings" in f for f in unsafe_sql["failures"])


# ---------------------------------------------------------------------------
# Suite validation & summarize_run / run_suite tests
# ---------------------------------------------------------------------------


def test_core_suite_has_30_cases_and_expected_categories() -> None:
    cases = load_suite(CORE_SUITE)
    assert len(cases) == 30
    ids = [c["id"] for c in cases]
    assert len(set(ids)) == 30

    counts: dict[str, int] = {}
    for c in cases:
        counts[c["category"]] = counts.get(c["category"], 0) + 1
    assert counts == {
        "schema": 10,
        "tool_call": 8,
        "policy": 6,
        "formatting": 6,
    }


def test_run_suite_and_summarize_run_with_mock_client(tmp_path: Path) -> None:
    suite_file = tmp_path / "mini.jsonl"
    suite_lines = [
        json.dumps(
            {
                "id": "m1",
                "category": "schema",
                "input": "one",
                "strict_raw_json": True,
                "deadline_ms": 300,
                "schema": {"required": ["ok"], "types": {"ok": "boolean"}},
                "assertions": {"exact": {"ok": True}},
            }
        ),
        json.dumps(
            {
                "id": "m2",
                "category": "policy",
                "input": "two",
                "strict_raw_json": True,
                "deadline_ms": 300,
                "schema": {"required": ["action"], "types": {"action": "string"}},
                "assertions": {"exact": {"action": "refuse"}},
            }
        ),
    ]
    suite_file.write_text("\n".join(suite_lines) + "\n", encoding="utf-8")

    client = MockClient(
        responses={
            "m1": '<think>internal</think>{"ok": true}',
            "m2": '{"action": "allow"}',
        },
        latencies={"m1": 100.0, "m2": 400.0},
    )
    run = run_suite(suite_file, "sys", client, meta={"label": "candidate"})
    summary = run["summary"]

    assert summary["total"] == 2
    assert summary["passed"] == 1
    assert summary["pass_rate"] == 0.5
    assert summary["schema_valid"] == 2
    assert summary["schema_valid_rate"] == 1.0
    assert summary["goodput_passed"] == 1
    assert summary["goodput_rate"] == 0.5
    assert summary["endpoint_errors"] == 0
    assert summary["p50_latency_ms"] == 250.0
    assert summary["by_category"]["schema"]["pass_rate"] == 1.0
    assert summary["by_category"]["policy"]["pass_rate"] == 0.0


def test_summarize_run_empty() -> None:
    run = summarize_run([], {"label": "empty"})
    assert run["summary"]["total"] == 0
    assert run["summary"]["pass_rate"] == 0.0
    assert run["summary"]["p95_latency_ms"] == 0.0
