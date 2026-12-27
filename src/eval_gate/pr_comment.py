"""GitHub-flavored Markdown PR comment renderer for EvalGate."""

from __future__ import annotations

from typing import Any

from eval_gate.report import (
    _as_float,
    _fmt_ms,
    _fmt_ms_delta,
    _fmt_pct,
    _fmt_pct_delta,
    _normalize_case_list,
    _normalize_metrics,
    _normalize_violations,
)

MARKER = "<!-- eval-gate-pr-comment -->"


def _md_cell(value: Any, max_len: int = 80) -> str:
    text = str(value if value is not None else "").replace("\r", " ").replace("\n", " ")
    text = " ".join(text.split())
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text.replace("|", "\\|").replace("`", "'")


def render_pr_comment(diff: dict[str, Any], report_url: str | None = None) -> str:
    """Render a concise GitHub PR Markdown comment summarizing an EvalGate diff."""
    verdict_raw = str(diff.get("verdict") or "").upper()
    if not verdict_raw:
        verdict_raw = "PASS" if diff.get("passed", True) else "BLOCKED"
    is_pass = verdict_raw == "PASS"

    header = "## ✅ EvalGate: PASS" if is_pass else "## ❌ EvalGate: BLOCKED"

    baseline = diff.get("baseline_meta") or diff.get("baseline") or {}
    candidate = diff.get("candidate_meta") or diff.get("candidate") or {}
    base_model = str(baseline.get("model") or "baseline")
    cand_model = str(candidate.get("model") or "candidate")
    prompt_path = str(
        candidate.get("prompt_path")
        or candidate.get("prompt")
        or baseline.get("prompt_path")
        or baseline.get("prompt")
        or "—"
    )

    metrics = _normalize_metrics(diff)
    violations = _normalize_violations(diff)
    cases = _normalize_case_list(diff)
    regressions = [c for c in cases if c.get("status") == "regression"]
    improvements = [c for c in cases if c.get("status") == "improvement"]

    lines: list[str] = [
        MARKER,
        header,
        "",
        f"**Baseline:** `{base_model}` &nbsp;|&nbsp; "
        f"**Candidate:** `{cand_model}` &nbsp;|&nbsp; "
        f"**Prompt:** `{prompt_path}`",
        "",
        "| Metric | Baseline | Candidate | Delta |",
        "| --- | ---: | ---: | ---: |",
        f"| Pass Rate | {_fmt_pct(metrics['pass_rate']['baseline'])} | "
        f"{_fmt_pct(metrics['pass_rate']['candidate'])} | "
        f"{_fmt_pct_delta(metrics['pass_rate']['delta'])} |",
        f"| JSON Schema Validity | {_fmt_pct(metrics['schema_valid_rate']['baseline'])} | "
        f"{_fmt_pct(metrics['schema_valid_rate']['candidate'])} | "
        f"{_fmt_pct_delta(metrics['schema_valid_rate']['delta'])} |",
        f"| Deadline Goodput | {_fmt_pct(metrics['goodput_rate']['baseline'])} | "
        f"{_fmt_pct(metrics['goodput_rate']['candidate'])} | "
        f"{_fmt_pct_delta(metrics['goodput_rate']['delta'])} |",
        f"| p95 Latency | {_fmt_ms(metrics['p95_latency_ms']['baseline'])} | "
        f"{_fmt_ms(metrics['p95_latency_ms']['candidate'])} | "
        f"{_fmt_ms_delta(metrics['p95_latency_ms']['delta'])} |",
        "",
    ]

    if violations:
        lines.append("### Policy Violations")
        lines.append("")
        for v in violations:
            lines.append(f"- {v}")
        lines.append("")

    if regressions:
        lines.append(
            f"<details><summary>Newly failing regressions ({len(regressions)})</summary>"
        )
        lines.append("")
        lines.append("| ID | Category | Latency | Failure Reason | Expected / Actual |")
        lines.append("| --- | --- | ---: | --- | --- |")
        for reg in regressions:
            cid = _md_cell(reg.get("id", ""), 32)
            cat = _md_cell(reg.get("category", ""), 20)
            lat = _fmt_ms(_as_float(reg.get("candidate_latency_ms", 0.0)))
            reasons = "; ".join(str(r) for r in (reg.get("candidate_failures") or []))
            reason_cell = _md_cell(reasons or "Failed checks", 90)
            exp = reg.get("expected") or ""
            act = reg.get("candidate_output") or ""
            if exp:
                snippet = f"Exp: {_md_cell(exp, 40)} / Act: {_md_cell(act, 40)}"
            else:
                snippet = f"Act: {_md_cell(act, 70)}"
            lines.append(
                f"| `{cid}` | `{cat}` | {lat} | {reason_cell} | {snippet} |"
            )
        lines.append("")
        lines.append("</details>")
        lines.append("")
    else:
        lines.append(
            f"No newly failing regressions ({len(improvements)} improvement(s))."
        )
        lines.append("")

    if report_url:
        lines.append(f"[View interactive HTML report]({report_url})")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
