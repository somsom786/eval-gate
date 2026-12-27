"""End-to-end CLI tests for eval-gate run, gate, and report subcommands."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from eval_gate.cli import main


def _write_json(path: Path, data: dict) -> Path:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def _make_run(
    *,
    model: str,
    prompt: str,
    pass_rate: float,
    schema_valid_rate: float,
    goodput_rate: float,
    p95_latency_ms: float,
    case_passed: bool,
    case_output: str,
    case_failures: list[str],
) -> dict:
    return {
        "meta": {
            "model": model,
            "prompt": prompt,
            "suite": "suites/core_v1.jsonl",
            "hardware_note": "local-test",
            "timestamp": "2026-12-27T18:00:00Z",
        },
        "summary": {
            "total": 2,
            "passed": 2 if case_passed else 1,
            "pass_rate": pass_rate,
            "schema_total": 2,
            "schema_valid": 2 if schema_valid_rate == 1.0 else 1,
            "schema_valid_rate": schema_valid_rate,
            "goodput_passed": 2 if goodput_rate == 1.0 else 1,
            "goodput_rate": goodput_rate,
            "endpoint_errors": 0,
            "p50_latency_ms": p95_latency_ms * 0.7,
            "p95_latency_ms": p95_latency_ms,
            "avg_completion_tokens": 42.0,
            "by_category": {
                "schema": {
                    "total": 2,
                    "passed": 2 if case_passed else 1,
                    "pass_rate": pass_rate,
                    "schema_valid": 2 if schema_valid_rate == 1.0 else 1,
                    "schema_valid_rate": schema_valid_rate,
                    "goodput_passed": 2 if goodput_rate == 1.0 else 1,
                    "goodput_rate": goodput_rate,
                    "p95_latency_ms": p95_latency_ms,
                }
            },
        },
        "cases": [
            {
                "id": "c1",
                "category": "schema",
                "title": "Case 1",
                "input": "Classify ticket #1",
                "raw_output": '{"ok": true}',
                "parsed_json": {"ok": True},
                "latency_ms": 200.0,
                "completion_tokens": 12,
                "deadline_ms": 2000.0,
                "endpoint_error": None,
                "schema_ok": True,
                "assertions_ok": True,
                "deadline_ok": True,
                "passed": True,
                "goodput_ok": True,
                "failures": [],
            },
            {
                "id": "c2",
                "category": "schema",
                "title": "Case 2",
                "input": "Classify ticket #2",
                "raw_output": case_output,
                "parsed_json": {"ok": True} if case_passed else None,
                "latency_ms": p95_latency_ms,
                "completion_tokens": 20,
                "deadline_ms": 2000.0,
                "endpoint_error": None,
                "schema_ok": case_passed,
                "assertions_ok": case_passed,
                "deadline_ok": True,
                "passed": case_passed,
                "goodput_ok": case_passed,
                "failures": case_failures,
            },
        ],
    }


def _policy_fixture(tmp_path: Path) -> Path:
    return _write_json(
        tmp_path / "policy.json",
        {
            "max_pass_rate_drop": 0.02,
            "max_schema_rate_drop": 0.0,
            "max_goodput_rate_drop": 0.05,
            "max_p95_latency_ratio": 1.6,
            "max_endpoint_errors": 0,
        },
    )


def test_cli_gate_pass_exit_code_zero(tmp_path: Path) -> None:
    baseline = _write_json(
        tmp_path / "baseline.json",
        _make_run(
            model="Qwen4-35B-A3B-PLE-Q4",
            prompt="prompts/v1.txt",
            pass_rate=1.0,
            schema_valid_rate=1.0,
            goodput_rate=1.0,
            p95_latency_ms=400.0,
            case_passed=True,
            case_output='{"ok": true}',
            case_failures=[],
        ),
    )
    candidate = _write_json(
        tmp_path / "candidate.json",
        _make_run(
            model="Qwen4-35B-A3B-PLE-Q4",
            prompt="prompts/v2.txt",
            pass_rate=1.0,
            schema_valid_rate=1.0,
            goodput_rate=1.0,
            p95_latency_ms=420.0,
            case_passed=True,
            case_output='{"ok": true}',
            case_failures=[],
        ),
    )
    policy = _policy_fixture(tmp_path)
    diff_out = tmp_path / "out" / "diff.json"
    comment_out = tmp_path / "out" / "pr_comment.md"
    html_out = tmp_path / "out" / "report.html"

    rc = main(
        [
            "gate",
            "--baseline",
            str(baseline),
            "--candidate",
            str(candidate),
            "--policy",
            str(policy),
            "--diff-out",
            str(diff_out),
            "--comment-out",
            str(comment_out),
            "--html-out",
            str(html_out),
            "--compare",
            str(baseline),
            str(candidate),
            "--report-url",
            "https://example.invalid/report.html",
        ]
    )
    assert rc == 0
    assert diff_out.exists()
    assert json.loads(diff_out.read_text(encoding="utf-8"))["verdict"] == "PASS"
    comment_text = comment_out.read_text(encoding="utf-8")
    assert "<!-- eval-gate-pr-comment -->" in comment_text
    assert "## ✅ EvalGate: PASS" in comment_text
    html_text = html_out.read_text(encoding="utf-8")
    assert 'id="multi-model-matrix"' in html_text


def test_cli_gate_blocked_exit_code_one_and_subprocess(tmp_path: Path) -> None:
    baseline = _write_json(
        tmp_path / "baseline.json",
        _make_run(
            model="Qwen4-35B-A3B-PLE-Q4",
            prompt="prompts/v1.txt",
            pass_rate=1.0,
            schema_valid_rate=1.0,
            goodput_rate=1.0,
            p95_latency_ms=400.0,
            case_passed=True,
            case_output='{"ok": true}',
            case_failures=[],
        ),
    )
    candidate = _write_json(
        tmp_path / "candidate.json",
        _make_run(
            model="Qwen4-35B-A3B-PLE-Q4",
            prompt="prompts/v2.txt",
            pass_rate=0.5,
            schema_valid_rate=0.5,
            goodput_rate=0.5,
            p95_latency_ms=900.0,
            case_passed=False,
            case_output="not json",
            case_failures=["json_parse: no valid JSON object found in output"],
        ),
    )
    policy = _policy_fixture(tmp_path)
    diff_out = tmp_path / "diff.json"
    comment_out = tmp_path / "pr_comment.md"
    html_out = tmp_path / "report.html"

    env = dict(os.environ)
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "eval_gate",
            "gate",
            "--baseline",
            str(baseline),
            "--candidate",
            str(candidate),
            "--policy",
            str(policy),
            "--diff-out",
            str(diff_out),
            "--comment-out",
            str(comment_out),
            "--html-out",
            str(html_out),
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 1
    assert "EvalGate: BLOCKED" in proc.stdout
    assert diff_out.exists()
    assert "## ❌ EvalGate: BLOCKED" in comment_out.read_text(encoding="utf-8")
    assert "BLOCKED" in html_out.read_text(encoding="utf-8")

    # Test standalone `report` subcommand on generated diff.json
    standalone_html = tmp_path / "standalone.html"
    rc_rep = main(
        [
            "report",
            "--diff",
            str(diff_out),
            "--out",
            str(standalone_html),
            "--title",
            "Custom EvalGate Report",
        ]
    )
    assert rc_rep == 0
    assert "Custom EvalGate Report" in standalone_html.read_text(encoding="utf-8")


def test_cli_run_mock(tmp_path: Path) -> None:
    suite = tmp_path / "mini.jsonl"
    suite.write_text(
        json.dumps(
            {
                "id": "m1",
                "category": "schema",
                "input": "Return empty json",
                "schema": {"required": []},
                "deadline_ms": 2000,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("Return JSON only.", encoding="utf-8")
    out_path = tmp_path / "run.json"

    rc = main(
        [
            "run",
            "--suite",
            str(suite),
            "--prompt",
            str(prompt),
            "--model",
            "mock-model",
            "--out",
            str(out_path),
            "--hardware-note",
            "ci-mock",
            "--mock",
        ]
    )
    assert rc == 0
    data = json.loads(out_path.read_text(encoding="utf-8"))
    assert data["meta"]["model"] == "mock-model"
    assert data["summary"]["total"] == 1
    assert data["summary"]["passed"] == 1
