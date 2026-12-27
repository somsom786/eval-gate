"""Deterministically re-grade recorded RTX 4070 runs against hardened core_v1.jsonl and generate interactive HTML report."""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eval_gate.client import CompletionResult
from eval_gate.grader import grade_case, load_suite, summarize_run
from eval_gate.policy import evaluate_gate, load_policy
from eval_gate.pr_comment import render_pr_comment
from eval_gate.report import render_html_report

SUITE_PATH = ROOT / "suites" / "core_v1.jsonl"
POLICY_PATH = ROOT / "configs" / "policy.json"
ART = ROOT / "artifacts"
DOCS = ROOT / "docs"
DOCS.mkdir(exist_ok=True)


def main() -> None:
    suite = {c["id"]: c for c in load_suite(SUITE_PATH)}
    run_files = [
        "qwen4_35b_a3b_v1_run1.json",
        "qwen4_35b_a3b_v1_run2.json",
        "qwen4_35b_a3b_v2_prompt.json",
        "gemma4_12b_v1_run1.json",
        "gemma4_12b_v1_run2.json",
        "qwen35_9b_v1_run1.json",
        "qwen35_9b_v1_run2.json",
    ]
    loaded = {}
    for name in run_files:
        p = ART / name
        data = json.loads(p.read_text(encoding="utf-8"))
        new_cases = [
            grade_case(
                suite[c["id"]],
                CompletionResult(
                    content=c["raw_output"],
                    latency_ms=c["latency_ms"],
                    completion_tokens=c["completion_tokens"],
                    error=c["endpoint_error"],
                ),
            )
            for c in data["cases"]
        ]
        updated = summarize_run(new_cases, data["meta"])
        p.write_text(json.dumps(updated, indent=2), encoding="utf-8")
        loaded[name] = updated
        s = updated["summary"]
        failed = [x["id"] for x in updated["cases"] if not x["passed"]]
        print(
            f"{name:30s} | pass={s['passed']:2d}/{s['total']} ({s['pass_rate']*100:5.1f}%) "
            f"| schema={s['schema_valid']:2d}/{s['schema_total']} ({s['schema_valid_rate']*100:5.1f}%) "
            f"| goodput={s['goodput_passed']:2d}/{s['total']} ({s['goodput_rate']*100:5.1f}%) "
            f"| p50={s['p50_latency_ms']:5.0f}ms p95={s['p95_latency_ms']:5.0f}ms | failed={failed}"
        )

    # Main branch CI artifacts: Qwen4 v1 Run 1 vs Run 2 (repeatability check -> PASS)
    shutil.copyfile(ART / "qwen4_35b_a3b_v1_run1.json", ART / "baseline.json")
    shutil.copyfile(ART / "qwen4_35b_a3b_v1_run2.json", ART / "candidate.json")

    policy = load_policy(POLICY_PATH)
    main_diff = evaluate_gate(loaded["qwen4_35b_a3b_v1_run1.json"], loaded["qwen4_35b_a3b_v1_run2.json"], policy)
    print(f"\n[main CI check] verdict={main_diff['verdict']} violations={main_diff['violations']}")

    reg_diff = evaluate_gate(loaded["qwen4_35b_a3b_v1_run1.json"], loaded["qwen4_35b_a3b_v2_prompt.json"], policy)
    print(
        f"[demo PR check] verdict={reg_diff['verdict']} regressions={len(reg_diff['regressions'])} "
        f"violations={reg_diff['violations']}"
    )

    compare_runs = [
        loaded["qwen4_35b_a3b_v1_run1.json"],
        loaded["qwen4_35b_a3b_v1_run2.json"],
        loaded["qwen4_35b_a3b_v2_prompt.json"],
        loaded["gemma4_12b_v1_run1.json"],
        loaded["gemma4_12b_v1_run2.json"],
        loaded["qwen35_9b_v1_run1.json"],
        loaded["qwen35_9b_v1_run2.json"],
    ]
    html = render_html_report(
        reg_diff,
        comparison_runs=compare_runs,
        title="EvalGate — Local RTX 4070 Prompt & Model Regression Report",
    )
    (DOCS / "report.html").write_text(html, encoding="utf-8")
    (ART / "demo_regression_diff.json").write_text(json.dumps(reg_diff, indent=2), encoding="utf-8")
    (ART / "demo_pr_comment.md").write_text(
        render_pr_comment(reg_diff, report_url="https://github.com/somsom786/eval-gate"),
        encoding="utf-8",
    )
    print(f"Wrote {DOCS / 'report.html'} ({len(html):,} bytes)")


if __name__ == "__main__":
    main()
