"""Gate policy evaluation comparing baseline and candidate evaluation runs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_POLICY: dict[str, Any] = {
    "max_pass_rate_drop": 0.02,
    "max_schema_rate_drop": 0.0,
    "max_goodput_rate_drop": 0.05,
    "max_p95_latency_ratio": 1.6,
    "max_endpoint_errors": 0,
}

_EPS = 1e-9


def load_policy(path: str | Path) -> dict[str, Any]:
    """Load policy thresholds from JSON, filling any omitted fields with defaults."""
    policy_path = Path(path)
    with policy_path.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)
    if not isinstance(raw, dict):
        raise ValueError(f"Policy file {policy_path} must contain a JSON object")
    merged = dict(DEFAULT_POLICY)
    merged.update(raw)
    return merged


def evaluate_gate(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    policy: dict[str, Any],
) -> dict[str, Any]:
    """Compare ``baseline`` and ``candidate`` runs against ``policy`` thresholds."""
    cfg = dict(DEFAULT_POLICY)
    cfg.update(policy)

    b_sum = baseline["summary"]
    c_sum = candidate["summary"]

    b_pr = float(b_sum.get("pass_rate", 0.0))
    c_pr = float(c_sum.get("pass_rate", 0.0))
    b_sr = float(b_sum.get("schema_valid_rate", 0.0))
    c_sr = float(c_sum.get("schema_valid_rate", 0.0))
    b_gr = float(b_sum.get("goodput_rate", 0.0))
    c_gr = float(c_sum.get("goodput_rate", 0.0))
    b_p50 = float(b_sum.get("p50_latency_ms", 0.0))
    c_p50 = float(c_sum.get("p50_latency_ms", 0.0))
    b_p95 = float(b_sum.get("p95_latency_ms", 0.0))
    c_p95 = float(c_sum.get("p95_latency_ms", 0.0))
    b_err = int(b_sum.get("endpoint_errors", 0))
    c_err = int(c_sum.get("endpoint_errors", 0))
    b_tok = float(b_sum.get("avg_completion_tokens", 0.0))
    c_tok = float(c_sum.get("avg_completion_tokens", 0.0))

    p95_ratio = round(c_p95 / b_p95, 4) if b_p95 > 0 else (1.0 if c_p95 == 0 else 999.0)

    metrics = {
        "pass_rate": {
            "baseline": round(b_pr, 4),
            "candidate": round(c_pr, 4),
            "delta": round(c_pr - b_pr, 4),
        },
        "schema_valid_rate": {
            "baseline": round(b_sr, 4),
            "candidate": round(c_sr, 4),
            "delta": round(c_sr - b_sr, 4),
        },
        "goodput_rate": {
            "baseline": round(b_gr, 4),
            "candidate": round(c_gr, 4),
            "delta": round(c_gr - b_gr, 4),
        },
        "p50_latency_ms": {
            "baseline": round(b_p50, 2),
            "candidate": round(c_p50, 2),
            "delta": round(c_p50 - b_p50, 2),
        },
        "p95_latency_ms": {
            "baseline": round(b_p95, 2),
            "candidate": round(c_p95, 2),
            "delta": round(c_p95 - b_p95, 2),
            "ratio": p95_ratio,
        },
        "endpoint_errors": {
            "baseline": b_err,
            "candidate": c_err,
            "delta": c_err - b_err,
        },
        "avg_completion_tokens": {
            "baseline": round(b_tok, 2),
            "candidate": round(c_tok, 2),
            "delta": round(c_tok - b_tok, 2),
        },
    }

    violations: list[str] = []

    pass_rate_drop = b_pr - c_pr
    max_pass_drop = float(cfg["max_pass_rate_drop"])
    if pass_rate_drop > max_pass_drop + _EPS:
        violations.append(
            f"Pass rate dropped by {pass_rate_drop * 100:.2f}pp "
            f"({b_pr * 100:.1f}% -> {c_pr * 100:.1f}%, max allowed drop {max_pass_drop * 100:.2f}pp)"
        )

    schema_rate_drop = b_sr - c_sr
    max_schema_drop = float(cfg["max_schema_rate_drop"])
    if schema_rate_drop > max_schema_drop + _EPS:
        violations.append(
            f"Schema valid rate dropped by {schema_rate_drop * 100:.2f}pp "
            f"({b_sr * 100:.1f}% -> {c_sr * 100:.1f}%, max allowed drop {max_schema_drop * 100:.2f}pp)"
        )

    goodput_rate_drop = b_gr - c_gr
    max_goodput_drop = float(cfg["max_goodput_rate_drop"])
    if goodput_rate_drop > max_goodput_drop + _EPS:
        violations.append(
            f"Goodput rate dropped by {goodput_rate_drop * 100:.2f}pp "
            f"({b_gr * 100:.1f}% -> {c_gr * 100:.1f}%, max allowed drop {max_goodput_drop * 100:.2f}pp)"
        )

    max_p95_ratio = float(cfg["max_p95_latency_ratio"])
    if b_p95 > 0 and (c_p95 / b_p95) > max_p95_ratio + _EPS:
        violations.append(
            f"p95 latency ratio {p95_ratio:.2f}x exceeded limit {max_p95_ratio:.2f}x "
            f"({b_p95:.1f}ms -> {c_p95:.1f}ms)"
        )

    max_errors = int(cfg["max_endpoint_errors"])
    if c_err > max_errors:
        violations.append(
            f"Candidate endpoint errors ({c_err}) exceeded max allowed ({max_errors})"
        )

    verdict = "PASS" if not violations else "BLOCKED"

    # Category deltas
    b_cats = b_sum.get("by_category") or {}
    c_cats = c_sum.get("by_category") or {}
    all_cat_names = sorted(set(b_cats) | set(c_cats))
    category_deltas: dict[str, dict[str, Any]] = {}
    for cat in all_cat_names:
        bc = b_cats.get(cat, {})
        cc = c_cats.get(cat, {})
        b_cat_pr = float(bc.get("pass_rate", 0.0))
        c_cat_pr = float(cc.get("pass_rate", 0.0))
        category_deltas[cat] = {
            "baseline_passed": int(bc.get("passed", 0)),
            "baseline_total": int(bc.get("total", 0)),
            "baseline_pass_rate": round(b_cat_pr, 4),
            "candidate_passed": int(cc.get("passed", 0)),
            "candidate_total": int(cc.get("total", 0)),
            "candidate_pass_rate": round(c_cat_pr, 4),
            "delta": round(c_cat_pr - b_cat_pr, 4),
        }

    # Join cases by ID
    b_cases = {c["id"]: c for c in baseline.get("cases", [])}
    c_cases = {c["id"]: c for c in candidate.get("cases", [])}
    ordered_ids: list[str] = [c["id"] for c in baseline.get("cases", [])]
    for c in candidate.get("cases", []):
        if c["id"] not in b_cases:
            ordered_ids.append(c["id"])

    all_cases: list[dict[str, Any]] = []
    regressions: list[dict[str, Any]] = []
    improvements: list[dict[str, Any]] = []

    for cid in ordered_ids:
        bc = b_cases.get(cid)
        cc = c_cases.get(cid)
        ref = cc or bc or {}
        b_passed = bool(bc["passed"]) if bc else False
        c_passed = bool(cc["passed"]) if cc else False

        if b_passed and not c_passed:
            status = "regression"
        elif not b_passed and c_passed:
            status = "improvement"
        elif b_passed and c_passed:
            status = "pass"
        else:
            status = "fail"

        joined = {
            "id": cid,
            "category": ref.get("category", "unknown"),
            "title": ref.get("title", cid),
            "input": ref.get("input", ""),
            "status": status,
            "baseline_passed": b_passed,
            "candidate_passed": c_passed,
            "baseline_goodput_ok": bool(bc["goodput_ok"]) if bc else False,
            "candidate_goodput_ok": bool(cc["goodput_ok"]) if cc else False,
            "baseline_latency_ms": float(bc["latency_ms"]) if bc else 0.0,
            "candidate_latency_ms": float(cc["latency_ms"]) if cc else 0.0,
            "baseline_output": bc["raw_output"] if bc else "",
            "candidate_output": cc["raw_output"] if cc else "",
            "baseline_failures": list(bc.get("failures", [])) if bc else [],
            "candidate_failures": list(cc.get("failures", [])) if cc else [],
        }
        all_cases.append(joined)
        if status == "regression":
            regressions.append(joined)
        elif status == "improvement":
            improvements.append(joined)

    return {
        "verdict": verdict,
        "violations": violations,
        "policy": cfg,
        "baseline_meta": dict(baseline.get("meta", {})),
        "candidate_meta": dict(candidate.get("meta", {})),
        "metrics": metrics,
        "category_deltas": category_deltas,
        "regressions": regressions,
        "improvements": improvements,
        "all_cases": all_cases,
    }
