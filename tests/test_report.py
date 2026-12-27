"""Tests for HTML report generator and GitHub PR Markdown commenter."""

from __future__ import annotations

import json
import re

from eval_gate.pr_comment import MARKER, render_pr_comment
from eval_gate.report import render_html_report


def _sample_blocked_diff() -> dict:
    return {
        "verdict": "BLOCKED",
        "violations": [
            "Pass rate dropped by 12.50pp (95.0% -> 82.5%, max allowed drop 2.00pp)",
            "Schema valid rate dropped by 5.00pp (100.0% -> 95.0%, max allowed drop 0.00pp)",
        ],
        "policy": {
            "max_pass_rate_drop": 0.02,
            "max_schema_rate_drop": 0.0,
            "max_goodput_rate_drop": 0.05,
            "max_p95_latency_ratio": 1.6,
            "max_endpoint_errors": 0,
        },
        "baseline_meta": {
            "model": "Qwen4-35B-A3B-PLE-Q4",
            "prompt": "prompts/support_v1.txt",
            "suite": "suites/core_v1.jsonl",
            "hardware_note": "RTX 4090 24GB / llama-server",
            "timestamp": "2026-12-27T18:00:00Z",
        },
        "candidate_meta": {
            "model": "Qwen4-35B-A3B-PLE-Q4",
            "prompt": "prompts/support_v2.txt",
            "suite": "suites/core_v1.jsonl",
            "hardware_note": "RTX 4090 24GB / llama-server",
            "timestamp": "2026-12-27T18:30:00Z",
        },
        "metrics": {
            "pass_rate": {"baseline": 0.95, "candidate": 0.825, "delta": -0.125},
            "schema_valid_rate": {"baseline": 1.0, "candidate": 0.95, "delta": -0.05},
            "goodput_rate": {"baseline": 0.95, "candidate": 0.80, "delta": -0.15},
            "p95_latency_ms": {
                "baseline": 1100.0,
                "candidate": 1480.0,
                "delta": 380.0,
                "ratio": 1.3455,
            },
        },
        "category_deltas": {
            "schema": {
                "baseline_passed": 6,
                "baseline_total": 6,
                "baseline_pass_rate": 1.0,
                "candidate_passed": 5,
                "candidate_total": 6,
                "candidate_pass_rate": 0.8333,
                "delta": -0.1667,
            },
            "tool_call": {
                "baseline_passed": 6,
                "baseline_total": 6,
                "baseline_pass_rate": 1.0,
                "candidate_passed": 6,
                "candidate_total": 6,
                "candidate_pass_rate": 1.0,
                "delta": 0.0,
            },
            "policy": {
                "baseline_passed": 6,
                "baseline_total": 6,
                "baseline_pass_rate": 1.0,
                "candidate_passed": 5,
                "candidate_total": 6,
                "candidate_pass_rate": 0.8333,
                "delta": -0.1667,
            },
            "formatting": {
                "baseline_passed": 5,
                "baseline_total": 6,
                "baseline_pass_rate": 0.8333,
                "candidate_passed": 6,
                "candidate_total": 6,
                "candidate_pass_rate": 1.0,
                "delta": 0.1667,
            },
        },
        "regressions": [
            {
                "id": "schema_01",
                "category": "schema",
                "status": "regression",
                "input": "Extract refund request for order #991",
                "baseline_passed": True,
                "candidate_passed": False,
                "baseline_latency_ms": 540.0,
                "candidate_latency_ms": 1420.0,
                "baseline_output": '{"action": "refund", "order_id": "991"}',
                "candidate_output": '{"action": "refund" | broken}',
                "baseline_failures": [],
                "candidate_failures": ["json_parse: no valid JSON object found in output"],
            }
        ],
        "improvements": [
            {
                "id": "fmt_02",
                "category": "formatting",
                "status": "improvement",
                "input": "Return strict raw JSON",
                "baseline_passed": False,
                "candidate_passed": True,
                "baseline_latency_ms": 610.0,
                "candidate_latency_ms": 480.0,
                "baseline_output": "```json\n{}\n```",
                "candidate_output": '{"ok": true}',
                "baseline_failures": ["strict_raw_json violated"],
                "candidate_failures": [],
            }
        ],
        "all_cases": [
            {
                "id": "schema_01",
                "category": "schema",
                "status": "regression",
                "input": "Extract refund request for order #991",
                "baseline_passed": True,
                "candidate_passed": False,
                "baseline_latency_ms": 540.0,
                "candidate_latency_ms": 1420.0,
                "baseline_output": '{"action": "refund", "order_id": "991"}',
                "candidate_output": '{"action": "refund" | broken}',
                "baseline_failures": [],
                "candidate_failures": ["json_parse: no valid JSON object found in output"],
            },
            {
                "id": "fmt_02",
                "category": "formatting",
                "status": "improvement",
                "input": "Return strict raw JSON",
                "baseline_passed": False,
                "candidate_passed": True,
                "baseline_latency_ms": 610.0,
                "candidate_latency_ms": 480.0,
                "baseline_output": "```json\n{}\n```",
                "candidate_output": '{"ok": true}',
                "baseline_failures": ["strict_raw_json violated"],
                "candidate_failures": [],
            },
        ],
    }


def _sample_pass_diff() -> dict:
    diff = _sample_blocked_diff()
    diff["verdict"] = "PASS"
    diff["violations"] = []
    diff["metrics"]["pass_rate"] = {"baseline": 0.95, "candidate": 0.96, "delta": 0.01}
    diff["metrics"]["schema_valid_rate"] = {"baseline": 1.0, "candidate": 1.0, "delta": 0.0}
    diff["metrics"]["goodput_rate"] = {"baseline": 0.95, "candidate": 0.96, "delta": 0.01}
    diff["metrics"]["p95_latency_ms"] = {
        "baseline": 1100.0,
        "candidate": 1020.0,
        "delta": -80.0,
        "ratio": 0.9273,
    }
    diff["regressions"] = []
    diff["all_cases"] = [diff["all_cases"][1]]
    return diff


def test_render_html_report_blocked_structure_and_kpis() -> None:
    html_out = render_html_report(_sample_blocked_diff())
    assert html_out.startswith("<!DOCTYPE html>")
    assert "</html>" in html_out
    assert "BLOCKED" in html_out
    assert "Policy Violations" in html_out
    assert "Pass Rate" in html_out
    assert "JSON Schema Validity" in html_out
    assert "Deadline Goodput" in html_out
    assert "p95 Latency" in html_out
    assert "82.5%" in html_out
    assert "-12.5 pp" in html_out
    assert "RTX 4090 24GB / llama-server" in html_out
    # Zero external CDNs
    assert "<link " not in html_out
    assert "<script src=" not in html_out


def test_render_html_report_pass_hides_violations_banner() -> None:
    html_out = render_html_report(_sample_pass_diff())
    assert "verdict-pass" in html_out
    assert 'class="violations-banner"' not in html_out


def test_render_html_report_escapes_script_injection() -> None:
    diff = _sample_blocked_diff()
    evil = '</script><script>alert("xss")</script><img src=x onerror=alert(1)>'
    diff["candidate_meta"]["model"] = evil
    diff["all_cases"][0]["candidate_output"] = evil
    diff["violations"] = [evil]

    html_out = render_html_report(diff, title=evil)
    assert '</script><script>alert("xss")</script>' not in html_out
    assert "<img src=x onerror=alert(1)>" not in html_out

    # Embedded JSON block must parse cleanly
    match = re.search(
        r'<script id="eval-data" type="application/json">(.*?)</script>',
        html_out,
        re.DOTALL,
    )
    assert match is not None
    parsed = json.loads(match.group(1))
    assert parsed["cases"][0]["candidate_output"] == evil


def test_render_html_report_multi_model_matrix() -> None:
    runs = [
        {
            "meta": {"model": "Qwen4-35B-A3B-PLE-Q4", "hardware_note": "RTX 4090"},
            "summary": {
                "pass_rate": 0.96,
                "schema_valid_rate": 1.0,
                "goodput_rate": 0.96,
                "p95_latency_ms": 980.0,
            },
        },
        {
            "meta": {"model": "Llama-3.3-8B-Q4", "hardware_note": "RTX 4090"},
            "summary": {
                "pass_rate": 0.84,
                "schema_valid_rate": 0.92,
                "goodput_rate": 0.80,
                "p95_latency_ms": 620.0,
            },
        },
    ]
    html_out = render_html_report(_sample_pass_diff(), comparison_runs=runs)
    assert 'id="multi-model-matrix"' in html_out
    assert "Qwen4-35B-A3B-PLE-Q4" in html_out
    assert "Llama-3.3-8B-Q4" in html_out
    assert "<svg " in html_out


def test_render_pr_comment_blocked_and_pass() -> None:
    blocked_md = render_pr_comment(
        _sample_blocked_diff(),
        report_url="https://example.invalid/report.html",
    )
    assert blocked_md.startswith(MARKER)
    assert "## ❌ EvalGate: BLOCKED" in blocked_md
    assert "### Policy Violations" in blocked_md
    assert "<details><summary>Newly failing regressions (1)</summary>" in blocked_md
    assert "`schema_01`" in blocked_md
    # Pipe inside output must be escaped so Markdown table stays intact
    assert "\\|" in blocked_md
    assert "[View interactive HTML report](https://example.invalid/report.html)" in blocked_md

    pass_md = render_pr_comment(_sample_pass_diff())
    assert pass_md.startswith(MARKER)
    assert "## ✅ EvalGate: PASS" in pass_md
    assert "### Policy Violations" not in pass_md
    assert "No newly failing regressions" in pass_md
