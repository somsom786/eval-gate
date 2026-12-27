"""Command-line interface for EvalGate (pure stdlib argparse)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from eval_gate.client import MockClient, OpenAICompatClient
from eval_gate.grader import run_suite
from eval_gate.policy import evaluate_gate, load_policy
from eval_gate.pr_comment import render_pr_comment
from eval_gate.report import render_html_report


def _load_json(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return data


def _write_text(path: str | Path, content: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def _write_json(path: str | Path, data: Any) -> None:
    _write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _cmd_run(args: argparse.Namespace) -> int:
    prompt_path = Path(args.prompt)
    system_prompt = prompt_path.read_text(encoding="utf-8")
    prompt_sha = hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()[:12]

    if args.mock:
        client: Any = MockClient(responses={}, default_latency_ms=120.0)
    else:
        api_key = (
            os.environ.get("EVAL_GATE_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
            or "not-needed"
        )
        client = OpenAICompatClient(
            base_url=args.base_url,
            model=args.model,
            api_key=api_key,
            timeout_s=args.timeout,
            temperature=0.0,
            seed=args.seed,
            max_tokens=args.max_tokens,
        )

    meta: dict[str, Any] = {
        "model": args.model,
        "prompt": str(args.prompt),
        "prompt_path": str(args.prompt),
        "prompt_sha256": prompt_sha,
        "suite": str(args.suite),
        "suite_path": str(args.suite),
        "base_url": "mock://local" if args.mock else args.base_url,
        "seed": args.seed,
        "max_tokens": args.max_tokens,
        "hardware_note": args.hardware_note or "",
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    run_result = run_suite(
        suite_path=args.suite,
        system_prompt=system_prompt,
        client=client,
        meta=meta,
    )
    _write_json(args.out, run_result)

    summary = run_result["summary"]
    print(
        f"EvalGate run complete: model={args.model} "
        f"pass_rate={summary['pass_rate'] * 100:.1f}% "
        f"schema_valid={summary['schema_valid_rate'] * 100:.1f}% "
        f"goodput={summary['goodput_rate'] * 100:.1f}% "
        f"p95={summary['p95_latency_ms']:.1f}ms -> {args.out}"
    )
    return 0


def _cmd_gate(args: argparse.Namespace) -> int:
    baseline = _load_json(args.baseline)
    candidate = _load_json(args.candidate)
    policy = load_policy(args.policy)

    diff = evaluate_gate(baseline, candidate, policy)
    diff.setdefault(
        "timestamp", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    if args.diff_out:
        _write_json(args.diff_out, diff)

    if args.comment_out:
        md = render_pr_comment(diff, report_url=args.report_url)
        _write_text(args.comment_out, md)

    if args.html_out:
        comparison_runs = (
            [_load_json(p) for p in args.compare] if args.compare else None
        )
        html_doc = render_html_report(diff, comparison_runs=comparison_runs)
        _write_text(args.html_out, html_doc)

    verdict = str(diff.get("verdict", "BLOCKED")).upper()
    violations = diff.get("violations") or []
    print(f"EvalGate: {verdict}")
    for v in violations:
        print(f"  - {v}")

    return 0 if verdict == "PASS" else 1


def _cmd_report(args: argparse.Namespace) -> int:
    diff = _load_json(args.diff)
    comparison_runs = [_load_json(p) for p in args.compare] if args.compare else None
    html_doc = render_html_report(
        diff,
        comparison_runs=comparison_runs,
        title=args.title,
    )
    _write_text(args.out, html_doc)
    print(f"EvalGate HTML report written to {args.out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eval-gate",
        description="Deterministic AI prompt and local-model regression PR gate.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # run
    p_run = sub.add_parser("run", help="Run an eval suite against an OpenAI-compatible endpoint.")
    p_run.add_argument("--suite", required=True, help="Path to JSONL evaluation suite.")
    p_run.add_argument("--prompt", required=True, help="Path to system prompt text file.")
    p_run.add_argument(
        "--base-url",
        default="http://127.0.0.1:8080/v1",
        help="OpenAI-compatible API base URL.",
    )
    p_run.add_argument("--model", required=True, help="Model identifier.")
    p_run.add_argument("--out", required=True, help="Output path for run JSON artifact.")
    p_run.add_argument("--seed", type=int, default=42, help="Deterministic sampling seed.")
    p_run.add_argument("--max-tokens", type=int, default=512, help="Max completion tokens.")
    p_run.add_argument("--timeout", type=float, default=120.0, help="HTTP timeout in seconds.")
    p_run.add_argument("--hardware-note", default="", help="Optional hardware metadata note.")
    p_run.add_argument(
        "--mock",
        action="store_true",
        help="Use offline MockClient instead of making live HTTP calls.",
    )
    p_run.set_defaults(func=_cmd_run)

    # gate
    p_gate = sub.add_parser(
        "gate",
        help="Compare baseline vs candidate runs against policy thresholds (exits 0=PASS, 1=BLOCKED).",
    )
    p_gate.add_argument("--baseline", required=True, help="Path to baseline run JSON.")
    p_gate.add_argument("--candidate", required=True, help="Path to candidate run JSON.")
    p_gate.add_argument("--policy", required=True, help="Path to policy JSON.")
    p_gate.add_argument("--diff-out", help="Optional output path for diff JSON.")
    p_gate.add_argument("--comment-out", help="Optional output path for PR Markdown comment.")
    p_gate.add_argument("--html-out", help="Optional output path for interactive HTML report.")
    p_gate.add_argument(
        "--compare",
        nargs="+",
        help="Optional list of run JSON files for multi-model comparison matrix.",
    )
    p_gate.add_argument("--report-url", help="Optional link to hosted HTML report in PR comment.")
    p_gate.set_defaults(func=_cmd_gate)

    # report
    p_report = sub.add_parser(
        "report",
        help="Render an offline interactive HTML report from a diff JSON artifact.",
    )
    p_report.add_argument("--diff", required=True, help="Path to diff JSON artifact.")
    p_report.add_argument("--out", required=True, help="Output path for HTML report.")
    p_report.add_argument(
        "--compare",
        nargs="+",
        help="Optional list of run JSON files for multi-model comparison matrix.",
    )
    p_report.add_argument(
        "--title",
        default="EvalGate Regression Report",
        help="Report page title.",
    )
    p_report.set_defaults(func=_cmd_report)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
