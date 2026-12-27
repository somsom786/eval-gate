"""Unit tests for eval_gate.policy."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from eval_gate.grader import summarize_run
from eval_gate.policy import DEFAULT_POLICY, evaluate_gate, load_policy

REPO_ROOT = Path(__file__).resolve().parents[1]
POLICY_FILE = REPO_ROOT / "configs" / "policy.json"


def _make_case(
    cid: str,
    category: str = "schema",
    passed: bool = True,
    schema_ok: bool = True,
    goodput_ok: bool = True,
    latency_ms: float = 100.0,
    endpoint_error: str | None = None,
    raw_output: str = '{"ok": true}',
) -> dict[str, Any]:
    return {
        "id": cid,
        "category": category,
        "title": f"Case {cid}",
        "input": f"input for {cid}",
        "raw_output": raw_output,
        "parsed_json": {"ok": True} if schema_ok else None,
        "latency_ms": latency_ms,
        "completion_tokens": 20,
        "deadline_ms": 1000.0,
        "endpoint_error": endpoint_error,
        "schema_ok": schema_ok,
        "assertions_ok": passed,
        "deadline_ok": goodput_ok,
        "passed": passed,
        "goodput_ok": goodput_ok,
        "failures": [] if passed else ["assertion(exact): mismatch"],
    }


def test_load_policy_from_repo_config() -> None:
    policy = load_policy(POLICY_FILE)
    assert policy == {
        "max_pass_rate_drop": 0.02,
        "max_schema_rate_drop": 0.0,
        "max_goodput_rate_drop": 0.05,
        "max_p95_latency_ratio": 1.6,
        "max_endpoint_errors": 0,
    }


def test_evaluate_gate_pass_when_equal_or_improved() -> None:
    base_cases = [
        _make_case("c1", "schema", passed=True, latency_ms=100.0),
        _make_case("c2", "policy", passed=False, goodput_ok=False, latency_ms=120.0),
    ]
    cand_cases = [
        _make_case("c1", "schema", passed=True, latency_ms=110.0),
        _make_case("c2", "policy", passed=True, goodput_ok=True, latency_ms=130.0),
    ]
    baseline = summarize_run(base_cases, {"label": "baseline"})
    candidate = summarize_run(cand_cases, {"label": "candidate"})

    decision = evaluate_gate(baseline, candidate, DEFAULT_POLICY)
    assert decision["verdict"] == "PASS"
    assert decision["violations"] == []
    assert decision["regressions"] == []
    assert len(decision["improvements"]) == 1
    assert decision["improvements"][0]["id"] == "c2"
    assert decision["category_deltas"]["policy"]["delta"] == 1.0


def test_evaluate_gate_blocked_on_pass_rate_and_schema_drop() -> None:
    base_cases = [_make_case(f"c{i}", "schema", passed=True) for i in range(10)]
    cand_cases = [_make_case(f"c{i}", "schema", passed=True) for i in range(9)] + [
        _make_case("c9", "schema", passed=False, schema_ok=False, goodput_ok=False)
    ]
    baseline = summarize_run(base_cases, {"label": "baseline"})
    candidate = summarize_run(cand_cases, {"label": "candidate"})

    decision = evaluate_gate(baseline, candidate, DEFAULT_POLICY)
    assert decision["verdict"] == "BLOCKED"
    assert any("Pass rate dropped" in v for v in decision["violations"])
    assert any("Schema valid rate dropped" in v for v in decision["violations"])
    assert any("Goodput rate dropped" in v for v in decision["violations"])
    assert len(decision["regressions"]) == 1
    assert decision["regressions"][0]["id"] == "c9"
    assert decision["regressions"][0]["status"] == "regression"


def test_evaluate_gate_pass_rate_drop_at_exact_threshold_passes() -> None:
    # 50 cases: 1 failure is exactly 0.02 drop (schema still valid, goodput drop 0.02 <= 0.05)
    base_cases = [_make_case(f"c{i}", "schema", passed=True) for i in range(50)]
    cand_cases = [_make_case(f"c{i}", "schema", passed=True) for i in range(49)] + [
        _make_case("c49", "schema", passed=False, schema_ok=True, goodput_ok=False)
    ]
    baseline = summarize_run(base_cases, {"label": "baseline"})
    candidate = summarize_run(cand_cases, {"label": "candidate"})

    decision = evaluate_gate(baseline, candidate, DEFAULT_POLICY)
    assert decision["verdict"] == "PASS"
    assert decision["violations"] == []


def test_evaluate_gate_blocked_on_p95_latency_ratio() -> None:
    base_cases = [_make_case(f"c{i}", latency_ms=100.0) for i in range(5)]
    cand_cases = [_make_case(f"c{i}", latency_ms=200.0) for i in range(5)]
    baseline = summarize_run(base_cases, {"label": "baseline"})
    candidate = summarize_run(cand_cases, {"label": "candidate"})

    decision = evaluate_gate(baseline, candidate, DEFAULT_POLICY)
    assert decision["verdict"] == "BLOCKED"
    assert decision["metrics"]["p95_latency_ms"]["ratio"] == 2.0
    assert any("p95 latency ratio" in v for v in decision["violations"])


def test_evaluate_gate_blocked_on_endpoint_errors() -> None:
    base_cases = [_make_case("c1", passed=True)]
    cand_cases = [
        _make_case(
            "c1",
            passed=True,
            schema_ok=True,
            goodput_ok=True,
            endpoint_error="HTTP 502: bad gateway",
        )
    ]
    baseline = summarize_run(base_cases, {"label": "baseline"})
    candidate = summarize_run(cand_cases, {"label": "candidate"})

    decision = evaluate_gate(baseline, candidate, DEFAULT_POLICY)
    assert decision["verdict"] == "BLOCKED"
    assert any("endpoint errors" in v.lower() for v in decision["violations"])


def test_evaluate_gate_all_cases_preserves_order_and_statuses() -> None:
    base_cases = [
        _make_case("c1", passed=True),
        _make_case("c2", passed=True),
        _make_case("c3", passed=False, goodput_ok=False),
        _make_case("c4", passed=False, goodput_ok=False),
    ]
    cand_cases = [
        _make_case("c1", passed=True),
        _make_case("c2", passed=False, goodput_ok=False),
        _make_case("c3", passed=True),
        _make_case("c4", passed=False, goodput_ok=False),
    ]
    baseline = summarize_run(base_cases, {"label": "baseline"})
    candidate = summarize_run(cand_cases, {"label": "candidate"})

    decision = evaluate_gate(baseline, candidate, DEFAULT_POLICY)
    statuses = [(c["id"], c["status"]) for c in decision["all_cases"]]
    assert statuses == [
        ("c1", "pass"),
        ("c2", "regression"),
        ("c3", "improvement"),
        ("c4", "fail"),
    ]
