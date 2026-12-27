"""Self-contained dark-editorial interactive HTML report generator for EvalGate."""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from typing import Any


def _safe_json_for_script(data: Any) -> str:
    """Serialize JSON safely for embedding inside a <script> tag."""
    raw = json.dumps(data, ensure_ascii=False)
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _fmt_pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def _fmt_pct_delta(delta: float) -> str:
    pts = delta * 100
    sign = "+" if pts > 0 else ""
    return f"{sign}{pts:.1f} pp"


def _fmt_ms(value: float) -> str:
    return f"{value:.0f} ms"


def _fmt_ms_delta(delta: float) -> str:
    sign = "+" if delta > 0 else ""
    return f"{sign}{delta:.0f} ms"


def _extract_summary(run_or_side: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(run_or_side, dict):
        return {}
    if isinstance(run_or_side.get("summary"), dict):
        return run_or_side["summary"]
    return run_or_side


def _pick_metric(summary: dict[str, Any], *keys: str, default: float = 0.0) -> float:
    for key in keys:
        if key in summary and summary[key] is not None:
            return _as_float(summary[key], default)
    return default


def _normalize_metrics(diff: dict[str, Any]) -> dict[str, dict[str, float]]:
    base_sum = _extract_summary(diff.get("baseline", {}))
    cand_sum = _extract_summary(diff.get("candidate", {}))
    raw_metrics = diff.get("metrics") or diff.get("deltas") or {}

    def resolve(
        metric_key: str,
        summary_keys: tuple[str, ...],
    ) -> dict[str, float]:
        entry = raw_metrics.get(metric_key)
        if isinstance(entry, dict) and "baseline" in entry and "candidate" in entry:
            b = _as_float(entry["baseline"])
            c = _as_float(entry["candidate"])
            d = _as_float(entry.get("delta"), c - b)
            return {"baseline": b, "candidate": c, "delta": d}
        b = _pick_metric(base_sum, *summary_keys)
        c = _pick_metric(cand_sum, *summary_keys)
        return {"baseline": b, "candidate": c, "delta": c - b}

    return {
        "pass_rate": resolve("pass_rate", ("pass_rate",)),
        "schema_valid_rate": resolve(
            "schema_valid_rate",
            ("schema_valid_rate", "json_schema_valid_rate", "schema_validity_rate"),
        ),
        "goodput_rate": resolve(
            "goodput_rate",
            ("goodput_rate", "deadline_goodput_rate", "deadline_goodput"),
        ),
        "p95_latency_ms": resolve(
            "p95_latency_ms",
            ("p95_latency_ms", "latency_p95_ms", "p95_ms"),
        ),
    }


def _normalize_violations(diff: dict[str, Any]) -> list[str]:
    raw = diff.get("violations") or []
    out: list[str] = []
    for item in raw:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            msg = item.get("message") or item.get("reason") or item.get("rule")
            if msg:
                out.append(str(msg))
            else:
                out.append(json.dumps(item, ensure_ascii=False))
        else:
            out.append(str(item))
    return out


def _normalize_categories(diff: dict[str, Any]) -> list[dict[str, Any]]:
    raw_by_cat = diff.get("category_deltas") or diff.get("by_category")
    rows: list[dict[str, Any]] = []
    if isinstance(raw_by_cat, dict) and raw_by_cat:
        for cat, info in raw_by_cat.items():
            if not isinstance(info, dict):
                continue
            b_rate = _as_float(
                info.get("baseline_pass_rate", info.get("baseline", 0.0))
            )
            c_rate = _as_float(
                info.get("candidate_pass_rate", info.get("candidate", 0.0))
            )
            delta = _as_float(info.get("delta"), c_rate - b_rate)
            total = int(
                info.get(
                    "candidate_total",
                    info.get(
                        "total",
                        info.get("baseline_total", info.get("count", 0)),
                    ),
                )
                or 0
            )
            rows.append(
                {
                    "category": str(cat),
                    "total": total,
                    "baseline_pass_rate": b_rate,
                    "candidate_pass_rate": c_rate,
                    "delta": delta,
                }
            )
        return rows

    base_cats = _extract_summary(diff.get("baseline", {})).get("by_category") or {}
    cand_cats = _extract_summary(diff.get("candidate", {})).get("by_category") or {}
    all_cats = list(dict.fromkeys([*base_cats.keys(), *cand_cats.keys()]))
    for cat in all_cats:
        b_info = base_cats.get(cat) or {}
        c_info = cand_cats.get(cat) or {}
        b_rate = _as_float(b_info.get("pass_rate", 0.0))
        c_rate = _as_float(c_info.get("pass_rate", 0.0))
        total = int(c_info.get("total", b_info.get("total", 0)) or 0)
        rows.append(
            {
                "category": str(cat),
                "total": total,
                "baseline_pass_rate": b_rate,
                "candidate_pass_rate": c_rate,
                "delta": c_rate - b_rate,
            }
        )
    return rows


def _normalize_case_list(diff: dict[str, Any]) -> list[dict[str, Any]]:
    """Produce a unified list of case comparison dicts for the interactive explorer."""
    cases = diff.get("all_cases") or diff.get("cases")
    if isinstance(cases, list) and cases:
        normalized: list[dict[str, Any]] = []
        for idx, c in enumerate(cases):
            if not isinstance(c, dict):
                continue
            b_pass = bool(c.get("baseline_passed", False))
            c_pass = bool(c.get("candidate_passed", False))
            status = str(c.get("status") or "").lower()
            if not status:
                if b_pass and not c_pass:
                    status = "regression"
                elif not b_pass and c_pass:
                    status = "improvement"
                elif c_pass:
                    status = "pass"
                else:
                    status = "fail"
            normalized.append(
                {
                    "id": str(c.get("id") or f"case_{idx + 1}"),
                    "category": str(c.get("category") or "general"),
                    "status": status,
                    "input": str(c.get("input") or c.get("prompt") or ""),
                    "baseline_passed": b_pass,
                    "candidate_passed": c_pass,
                    "baseline_output": str(c.get("baseline_output") or ""),
                    "candidate_output": str(c.get("candidate_output") or ""),
                    "baseline_latency_ms": _as_float(c.get("baseline_latency_ms", 0.0)),
                    "candidate_latency_ms": _as_float(
                        c.get("candidate_latency_ms", c.get("latency_ms", 0.0))
                    ),
                    "baseline_failures": list(c.get("baseline_failures") or []),
                    "candidate_failures": list(
                        c.get("candidate_failures")
                        or c.get("failures")
                        or c.get("reasons")
                        or []
                    ),
                    "expected": str(c.get("expected") or ""),
                }
            )
        return normalized

    # Fallback: combine regressions, improvements, and any raw baseline/candidate cases
    by_id: dict[str, dict[str, Any]] = {}
    for item in diff.get("regressions") or []:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or f"reg_{len(by_id) + 1}")
        by_id[cid] = {
            "id": cid,
            "category": str(item.get("category") or "general"),
            "status": "regression",
            "input": str(item.get("input") or item.get("prompt") or ""),
            "baseline_passed": True,
            "candidate_passed": False,
            "baseline_output": str(item.get("baseline_output") or ""),
            "candidate_output": str(
                item.get("candidate_output") or item.get("actual") or ""
            ),
            "baseline_latency_ms": _as_float(item.get("baseline_latency_ms", 0.0)),
            "candidate_latency_ms": _as_float(
                item.get("candidate_latency_ms", item.get("latency_ms", 0.0))
            ),
            "baseline_failures": list(item.get("baseline_failures") or []),
            "candidate_failures": list(
                item.get("candidate_failures")
                or item.get("failures")
                or ([item["reason"]] if item.get("reason") else [])
            ),
            "expected": str(item.get("expected") or ""),
        }

    for item in diff.get("improvements") or []:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or f"imp_{len(by_id) + 1}")
        by_id[cid] = {
            "id": cid,
            "category": str(item.get("category") or "general"),
            "status": "improvement",
            "input": str(item.get("input") or item.get("prompt") or ""),
            "baseline_passed": False,
            "candidate_passed": True,
            "baseline_output": str(item.get("baseline_output") or ""),
            "candidate_output": str(
                item.get("candidate_output") or item.get("actual") or ""
            ),
            "baseline_latency_ms": _as_float(item.get("baseline_latency_ms", 0.0)),
            "candidate_latency_ms": _as_float(
                item.get("candidate_latency_ms", item.get("latency_ms", 0.0))
            ),
            "baseline_failures": list(item.get("baseline_failures") or []),
            "candidate_failures": list(item.get("candidate_failures") or []),
            "expected": str(item.get("expected") or ""),
        }

    return list(by_id.values())


def _render_multi_model_section(comparison_runs: list[dict[str, Any]] | None) -> str:
    if not comparison_runs:
        return ""

    models: list[dict[str, Any]] = []
    for idx, run in enumerate(comparison_runs):
        if not isinstance(run, dict):
            continue
        meta = run.get("meta") if isinstance(run.get("meta"), dict) else {}
        summary = _extract_summary(run)
        base_name = str(run.get("model") or meta.get("model") or f"Model {idx + 1}")
        prompt_id = str(run.get("prompt_id") or meta.get("prompt_id") or "").strip()
        display_name = f"{base_name} · {prompt_id}" if prompt_id else base_name
        models.append(
            {
                "model": display_name,
                "hardware": str(
                    run.get("hardware_note") or meta.get("hardware_note") or "—"
                ),
                "pass_rate": _pick_metric(summary, "pass_rate"),
                "schema_valid_rate": _pick_metric(
                    summary,
                    "schema_valid_rate",
                    "json_schema_valid_rate",
                    "schema_validity_rate",
                ),
                "goodput_rate": _pick_metric(
                    summary,
                    "goodput_rate",
                    "deadline_goodput_rate",
                    "deadline_goodput",
                ),
                "p95_latency_ms": _pick_metric(
                    summary, "p95_latency_ms", "latency_p95_ms", "p95_ms"
                ),
            }
        )

    if not models:
        return ""

    # Build table rows
    table_rows = []
    for m in models:
        table_rows.append(
            "<tr>"
            f'<td class="mono">{_esc(m["model"])}</td>'
            f'<td class="num">{_fmt_pct(m["pass_rate"])}</td>'
            f'<td class="num">{_fmt_pct(m["schema_valid_rate"])}</td>'
            f'<td class="num">{_fmt_pct(m["goodput_rate"])}</td>'
            f'<td class="num">{_fmt_ms(m["p95_latency_ms"])}</td>'
            f'<td class="muted">{_esc(m["hardware"])}</td>'
            "</tr>"
        )

    # Build inline SVG horizontal grouped bar chart for quality metrics (0-100%)
    row_h = 54
    top_pad = 30
    left_pad = 250
    right_pad = 60
    chart_w = 780
    bar_area_w = chart_w - left_pad - right_pad
    chart_h = top_pad + len(models) * row_h + 18

    svg_bars = [
        f'<svg viewBox="0 0 {chart_w} {chart_h}" class="matrix-svg" role="img" '
        'aria-label="Multi-model quality comparison chart">',
        # Legend
        f'<g transform="translate({left_pad}, 14)" font-size="11" fill="#9a968c">',
        '<rect x="0" y="-8" width="10" height="10" rx="2" fill="#52c48a"/>',
        '<text x="15" y="1">Pass Rate</text>',
        '<rect x="92" y="-8" width="10" height="10" rx="2" fill="#d49b6a"/>',
        '<text x="107" y="1">Schema Validity</text>',
        '<rect x="218" y="-8" width="10" height="10" rx="2" fill="#6aa9d4"/>',
        '<text x="233" y="1">Deadline Goodput</text>',
        "</g>",
    ]

    # Vertical gridlines at 0%, 25%, 50%, 75%, 100%
    for tick in (0.0, 0.25, 0.5, 0.75, 1.0):
        x = left_pad + tick * bar_area_w
        svg_bars.append(
            f'<line x1="{x:.1f}" y1="{top_pad - 4}" x2="{x:.1f}" '
            f'y2="{chart_h - 14}" stroke="#262c36" stroke-dasharray="3,3"/>'
        )
        svg_bars.append(
            f'<text x="{x:.1f}" y="{chart_h - 2}" text-anchor="middle" '
            f'font-size="10" fill="#7d7a72">{int(tick * 100)}%</text>'
        )

    for i, m in enumerate(models):
        y0 = top_pad + i * row_h
        label = m["model"]
        if len(label) > 36:
            label = label[:35] + "…"
        svg_bars.append(
            f'<text x="{left_pad - 10}" y="{y0 + 23}" text-anchor="end" '
            f'font-size="12" fill="#f1ede4" font-family="ui-monospace, monospace">'
            f"{_esc(label)}</text>"
        )
        series = [
            (m["pass_rate"], "#52c48a", 4),
            (m["schema_valid_rate"], "#d49b6a", 18),
            (m["goodput_rate"], "#6aa9d4", 32),
        ]
        for val, color, dy in series:
            clamped = max(0.0, min(1.0, val))
            w = clamped * bar_area_w
            svg_bars.append(
                f'<rect x="{left_pad}" y="{y0 + dy}" width="{w:.1f}" height="10" '
                f'rx="3" fill="{color}"/>'
            )
            svg_bars.append(
                f'<text x="{left_pad + w + 6:.1f}" y="{y0 + dy + 9}" '
                f'font-size="10" fill="#c7c2b6">{_fmt_pct(val)}</text>'
            )

    svg_bars.append("</svg>")

    # Latency bar chart
    max_lat = max((m["p95_latency_ms"] for m in models), default=1.0) or 1.0
    lat_row_h = 34
    lat_h = 24 + len(models) * lat_row_h + 10
    lat_svg = [
        f'<svg viewBox="0 0 {chart_w} {lat_h}" class="matrix-svg" role="img" '
        'aria-label="Multi-model p95 latency comparison chart">',
        f'<text x="{left_pad}" y="14" font-size="11" fill="#9a968c">'
        "p95 Latency (ms — lower is better)</text>",
    ]
    for i, m in enumerate(models):
        y0 = 24 + i * lat_row_h
        label = m["model"]
        if len(label) > 36:
            label = label[:35] + "…"
        w = max(2.0, (m["p95_latency_ms"] / max_lat) * bar_area_w)
        lat_svg.append(
            f'<text x="{left_pad - 10}" y="{y0 + 16}" text-anchor="end" '
            f'font-size="12" fill="#f1ede4" font-family="ui-monospace, monospace">'
            f"{_esc(label)}</text>"
        )
        lat_svg.append(
            f'<rect x="{left_pad}" y="{y0 + 5}" width="{w:.1f}" height="14" '
            f'rx="3" fill="#d49b6a" opacity="0.85"/>'
        )
        lat_svg.append(
            f'<text x="{left_pad + w + 6:.1f}" y="{y0 + 16}" '
            f'font-size="11" fill="#f1ede4">{_fmt_ms(m["p95_latency_ms"])}</text>'
        )
    lat_svg.append("</svg>")

    return (
        '<section class="panel" id="multi-model-matrix">'
        '<div class="panel-head">'
        "<h2>Multi-Model Comparison Matrix</h2>"
        f'<span class="muted">{len(models)} local models evaluated</span>'
        "</div>"
        '<div class="table-wrap">'
        '<table class="data-table">'
        "<thead><tr>"
        "<th>Model</th>"
        '<th class="num">Pass Rate</th>'
        '<th class="num">JSON Schema</th>'
        '<th class="num">Deadline Goodput</th>'
        '<th class="num">p95 Latency</th>'
        "<th>Hardware</th>"
        "</tr></thead>"
        f'<tbody>{"".join(table_rows)}</tbody>'
        "</table>"
        "</div>"
        '<div class="charts-grid">'
        f'<div class="chart-card">{"".join(svg_bars)}</div>'
        f'<div class="chart-card">{"".join(lat_svg)}</div>'
        "</div>"
        "</section>"
    )


def render_html_report(
    diff: dict[str, Any],
    comparison_runs: list[dict[str, Any]] | None = None,
    title: str = "EvalGate Regression Report",
) -> str:
    """Render a self-contained dark-editorial interactive HTML report."""
    verdict_raw = str(diff.get("verdict") or "").upper()
    if not verdict_raw:
        verdict_raw = "PASS" if diff.get("passed", True) else "BLOCKED"
    is_pass = verdict_raw == "PASS"
    verdict_label = "PASS" if is_pass else "BLOCKED"

    baseline = diff.get("baseline_meta") or diff.get("baseline") or {}
    candidate = diff.get("candidate_meta") or diff.get("candidate") or {}
    base_model = str(baseline.get("model") or "baseline")
    cand_model = str(candidate.get("model") or "candidate")
    base_prompt = str(baseline.get("prompt_id") or baseline.get("prompt_path") or baseline.get("prompt") or "")
    cand_prompt = str(candidate.get("prompt_id") or candidate.get("prompt_path") or candidate.get("prompt") or "")
    if base_prompt and cand_prompt and base_prompt != cand_prompt:
        prompt_path = f"{base_prompt} -> {cand_prompt}"
    else:
        prompt_path = cand_prompt or base_prompt or "—"
    suite_path = str(
        candidate.get("suite_path")
        or candidate.get("suite")
        or baseline.get("suite_path")
        or baseline.get("suite")
        or "—"
    )
    hardware_note = str(
        candidate.get("hardware_note")
        or baseline.get("hardware_note")
        or diff.get("hardware_note")
        or "local"
    )
    timestamp = str(
        diff.get("timestamp")
        or candidate.get("timestamp")
        or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    metrics = _normalize_metrics(diff)
    violations = _normalize_violations(diff)
    categories = _normalize_categories(diff)
    cases = _normalize_case_list(diff)

    # KPI cards
    kpi_specs = [
        ("Pass Rate", metrics["pass_rate"], True),
        ("JSON Schema Validity", metrics["schema_valid_rate"], True),
        ("Deadline Goodput", metrics["goodput_rate"], True),
        ("p95 Latency", metrics["p95_latency_ms"], False),
    ]
    kpi_html_parts: list[str] = []
    for label, m, is_rate in kpi_specs:
        if is_rate:
            base_s = _fmt_pct(m["baseline"])
            cand_s = _fmt_pct(m["candidate"])
            delta_s = _fmt_pct_delta(m["delta"])
            if m["delta"] > 1e-6:
                cls = "delta-pos"
            elif m["delta"] < -1e-6:
                cls = "delta-neg"
            else:
                cls = "delta-flat"
        else:
            base_s = _fmt_ms(m["baseline"])
            cand_s = _fmt_ms(m["candidate"])
            delta_s = _fmt_ms_delta(m["delta"])
            # For latency, lower is better
            if m["delta"] < -1.0:
                cls = "delta-pos"
            elif m["delta"] > 1.0:
                cls = "delta-neg"
            else:
                cls = "delta-flat"

        kpi_html_parts.append(
            '<div class="kpi-card">'
            f'<div class="kpi-label">{_esc(label)}</div>'
            f'<div class="kpi-main">{_esc(cand_s)}</div>'
            '<div class="kpi-sub">'
            f'<span class="muted">{_esc(base_s)} &rarr; {_esc(cand_s)}</span>'
            f'<span class="kpi-delta {cls}">{_esc(delta_s)}</span>'
            "</div>"
            "</div>"
        )

    # Violations banner
    violations_html = ""
    if not is_pass or violations:
        items_li = "".join(f"<li>{_esc(v)}</li>" for v in violations)
        if not items_li:
            items_li = "<li>Gate verdict is BLOCKED (policy threshold exceeded).</li>"
        violations_html = (
            '<section class="violations-banner" role="alert">'
            '<div class="violations-title">Policy Violations — Merge Blocked</div>'
            f"<ul>{items_li}</ul>"
            "</section>"
        )

    # Category breakdown rows
    cat_rows_html = []
    for cat in categories:
        d = cat["delta"]
        d_cls = "delta-pos" if d > 1e-6 else ("delta-neg" if d < -1e-6 else "delta-flat")
        bar_w = max(0.0, min(100.0, cat["candidate_pass_rate"] * 100.0))
        cat_rows_html.append(
            "<tr>"
            f'<td class="mono">{_esc(cat["category"])}</td>'
            f'<td class="num">{cat["total"]}</td>'
            f'<td class="num">{_fmt_pct(cat["baseline_pass_rate"])}</td>'
            f'<td class="num">{_fmt_pct(cat["candidate_pass_rate"])}</td>'
            f'<td class="num"><span class="{d_cls}">{_fmt_pct_delta(d)}</span></td>'
            '<td><div class="mini-bar-track">'
            f'<div class="mini-bar-fill" style="width:{bar_w:.1f}%"></div>'
            "</div></td>"
            "</tr>"
        )
    if not cat_rows_html:
        cat_rows_html.append(
            '<tr><td colspan="6" class="muted">No category breakdown available.</td></tr>'
        )

    multi_model_html = _render_multi_model_section(comparison_runs)

    embedded_payload = {
        "verdict": verdict_label,
        "cases": cases,
    }
    safe_json = _safe_json_for_script(embedded_payload)

    reg_count = sum(1 for c in cases if c["status"] == "regression")
    imp_count = sum(1 for c in cases if c["status"] == "improvement")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(title)}</title>
<style>
  :root {{
    --bg: #0c0e11;
    --surface: #14171d;
    --surface-2: #1a1e26;
    --border: #262c36;
    --text: #f1ede4;
    --muted: #9a968c;
    --accent: #d49b6a;
    --pass: #52c48a;
    --fail: #e05d5d;
    --info: #6aa9d4;
    --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: var(--sans);
    line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }}
  .wrap {{
    max-width: 1220px;
    margin: 0 auto;
    padding: 32px 24px 64px;
  }}
  header.hero {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: flex-start;
    gap: 16px;
    padding-bottom: 24px;
    border-bottom: 1px solid var(--border);
    margin-bottom: 24px;
  }}
  .hero-kicker {{
    font-size: 11px;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: var(--accent);
    font-weight: 600;
    margin-bottom: 6px;
  }}
  h1 {{
    margin: 0 0 12px;
    font-size: 28px;
    font-weight: 650;
    letter-spacing: -0.02em;
  }}
  h2 {{
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    letter-spacing: -0.01em;
  }}
  .meta-row {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }}
  .meta-chip {{
    font-size: 12px;
    background: var(--surface);
    border: 1px solid var(--border);
    padding: 4px 10px;
    border-radius: 999px;
    color: var(--muted);
  }}
  .meta-chip strong {{
    color: var(--text);
    font-weight: 500;
  }}
  .verdict-pill {{
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 10px 18px;
    border-radius: 999px;
    font-family: var(--mono);
    font-weight: 700;
    font-size: 14px;
    letter-spacing: 0.08em;
    border: 1px solid transparent;
  }}
  .verdict-pass {{
    background: rgba(82, 196, 138, 0.14);
    color: var(--pass);
    border-color: rgba(82, 196, 138, 0.4);
  }}
  .verdict-blocked {{
    background: rgba(224, 93, 93, 0.14);
    color: var(--fail);
    border-color: rgba(224, 93, 93, 0.45);
  }}
  .violations-banner {{
    background: rgba(224, 93, 93, 0.10);
    border: 1px solid rgba(224, 93, 93, 0.45);
    border-left: 4px solid var(--fail);
    border-radius: 10px;
    padding: 16px 20px;
    margin-bottom: 24px;
  }}
  .violations-title {{
    color: var(--fail);
    font-weight: 650;
    font-size: 14px;
    margin-bottom: 8px;
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }}
  .violations-banner ul {{
    margin: 0;
    padding-left: 20px;
    color: var(--text);
    font-size: 14px;
  }}
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 16px;
    margin-bottom: 24px;
  }}
  .kpi-card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 18px 20px;
  }}
  .kpi-label {{
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--muted);
    margin-bottom: 8px;
  }}
  .kpi-main {{
    font-size: 30px;
    font-weight: 650;
    font-family: var(--mono);
    letter-spacing: -0.02em;
    margin-bottom: 8px;
  }}
  .kpi-sub {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 12px;
    font-family: var(--mono);
  }}
  .kpi-delta {{
    padding: 2px 8px;
    border-radius: 999px;
    font-weight: 600;
  }}
  .delta-pos {{ color: var(--pass); background: rgba(82, 196, 138, 0.12); }}
  .delta-neg {{ color: var(--fail); background: rgba(224, 93, 93, 0.14); }}
  .delta-flat {{ color: var(--muted); background: rgba(154, 150, 140, 0.12); }}
  .panel {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 20px;
    margin-bottom: 24px;
  }}
  .panel-head {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
    margin-bottom: 16px;
  }}
  .table-wrap {{
    overflow-x: auto;
  }}
  .data-table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
  }}
  .data-table th {{
    text-align: left;
    color: var(--muted);
    font-weight: 500;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    padding: 10px 12px;
    border-bottom: 1px solid var(--border);
  }}
  .data-table td {{
    padding: 11px 12px;
    border-bottom: 1px solid rgba(38, 44, 54, 0.6);
  }}
  .data-table tr:last-child td {{ border-bottom: none; }}
  .num {{ text-align: right; font-family: var(--mono); }}
  .mono {{ font-family: var(--mono); }}
  .muted {{ color: var(--muted); }}
  .mini-bar-track {{
    width: 120px;
    height: 7px;
    background: var(--surface-2);
    border-radius: 999px;
    overflow: hidden;
  }}
  .mini-bar-fill {{
    height: 100%;
    background: var(--accent);
    border-radius: 999px;
  }}
  .charts-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
    gap: 16px;
    margin-top: 18px;
  }}
  .chart-card {{
    background: var(--surface-2);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px;
  }}
  .matrix-svg {{
    width: 100%;
    height: auto;
    display: block;
  }}
  .controls {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    margin-bottom: 16px;
  }}
  .filter-group {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }}
  .filter-btn {{
    background: var(--surface-2);
    border: 1px solid var(--border);
    color: var(--muted);
    padding: 6px 12px;
    border-radius: 999px;
    font-size: 12px;
    cursor: pointer;
    transition: all 0.12s ease;
  }}
  .filter-btn:hover {{
    color: var(--text);
    border-color: var(--accent);
  }}
  .filter-btn.active {{
    background: rgba(212, 155, 106, 0.16);
    border-color: var(--accent);
    color: var(--accent);
    font-weight: 600;
  }}
  .search-input {{
    background: var(--surface-2);
    border: 1px solid var(--border);
    color: var(--text);
    padding: 7px 12px;
    border-radius: 8px;
    font-size: 13px;
    min-width: 240px;
  }}
  .search-input:focus {{
    outline: none;
    border-color: var(--accent);
  }}
  .case-list {{
    display: flex;
    flex-direction: column;
    gap: 10px;
  }}
  .case-item {{
    background: var(--surface-2);
    border: 1px solid var(--border);
    border-radius: 10px;
    overflow: hidden;
  }}
  .case-item.status-regression {{
    border-left: 3px solid var(--fail);
  }}
  .case-item.status-improvement {{
    border-left: 3px solid var(--pass);
  }}
  .case-summary {{
    width: 100%;
    background: transparent;
    border: none;
    color: inherit;
    padding: 12px 16px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    cursor: pointer;
    text-align: left;
    font-family: inherit;
  }}
  .case-summary:hover {{
    background: rgba(255, 255, 255, 0.02);
  }}
  .case-left {{
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }}
  .badge {{
    font-family: var(--mono);
    font-size: 11px;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 999px;
    text-transform: uppercase;
  }}
  .badge-regression {{ background: rgba(224, 93, 93, 0.18); color: var(--fail); }}
  .badge-improvement {{ background: rgba(82, 196, 138, 0.18); color: var(--pass); }}
  .badge-pass {{ background: rgba(82, 196, 138, 0.10); color: var(--pass); }}
  .badge-fail {{ background: rgba(224, 93, 93, 0.10); color: var(--fail); }}
  .badge-cat {{
    background: rgba(212, 155, 106, 0.14);
    color: var(--accent);
  }}
  .case-detail {{
    display: none;
    padding: 0 16px 16px;
    border-top: 1px solid var(--border);
  }}
  .case-item.open .case-detail {{
    display: block;
  }}
  .detail-block {{
    margin-top: 12px;
  }}
  .detail-label {{
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--muted);
    margin-bottom: 6px;
  }}
  .diff-cols {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
    gap: 12px;
  }}
  pre.code-box {{
    margin: 0;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 12px;
    font-family: var(--mono);
    font-size: 12px;
    white-space: pre-wrap;
    word-break: break-word;
    max-height: 260px;
    overflow: auto;
    color: var(--text);
  }}
  .failure-list {{
    margin: 0;
    padding-left: 18px;
    color: var(--fail);
    font-family: var(--mono);
    font-size: 12px;
  }}
  footer {{
    margin-top: 36px;
    text-align: center;
    font-size: 12px;
    color: var(--muted);
  }}
</style>
</head>
<body>
<div class="wrap">
  <header class="hero">
    <div>
      <div class="hero-kicker">EvalGate &middot; Deterministic Regression Gate</div>
      <h1>{_esc(title)}</h1>
      <div class="meta-row">
        <span class="meta-chip">Baseline: <strong class="mono">{_esc(base_model)}</strong></span>
        <span class="meta-chip">Candidate: <strong class="mono">{_esc(cand_model)}</strong></span>
        <span class="meta-chip">Prompt: <strong class="mono">{_esc(prompt_path)}</strong></span>
        <span class="meta-chip">Suite: <strong class="mono">{_esc(suite_path)}</strong></span>
        <span class="meta-chip">Hardware: <strong>{_esc(hardware_note)}</strong></span>
        <span class="meta-chip">Timestamp: <strong class="mono">{_esc(timestamp)}</strong></span>
      </div>
    </div>
    <div class="verdict-pill {"verdict-pass" if is_pass else "verdict-blocked"}">
      <span>{"&#10003;" if is_pass else "&#10007;"}</span>
      <span>{verdict_label}</span>
    </div>
  </header>

  {violations_html}

  <section class="kpi-grid" aria-label="Key Performance Indicators">
    {"".join(kpi_html_parts)}
  </section>

  {multi_model_html}

  <section class="panel" id="category-breakdown">
    <div class="panel-head">
      <h2>Category Breakdown</h2>
      <span class="muted">{len(categories)} categories</span>
    </div>
    <div class="table-wrap">
      <table class="data-table">
        <thead>
          <tr>
            <th>Category</th>
            <th class="num">Cases</th>
            <th class="num">Baseline</th>
            <th class="num">Candidate</th>
            <th class="num">Delta</th>
            <th>Candidate Bar</th>
          </tr>
        </thead>
        <tbody>
          {"".join(cat_rows_html)}
        </tbody>
      </table>
    </div>
  </section>

  <section class="panel" id="case-explorer">
    <div class="panel-head">
      <h2>Interactive Case Explorer</h2>
      <span class="muted" id="case-count-label">{len(cases)} cases ({reg_count} regressions, {imp_count} improvements)</span>
    </div>
    <div class="controls">
      <div class="filter-group" id="filter-group">
        <button type="button" class="filter-btn active" data-filter="all">All</button>
        <button type="button" class="filter-btn" data-filter="regression">Regressions Only ({reg_count})</button>
        <button type="button" class="filter-btn" data-filter="improvement">Improvements ({imp_count})</button>
        <button type="button" class="filter-btn" data-filter="cat:schema">Schema</button>
        <button type="button" class="filter-btn" data-filter="cat:tool_call">Tool-Call</button>
        <button type="button" class="filter-btn" data-filter="cat:policy">Policy</button>
        <button type="button" class="filter-btn" data-filter="cat:formatting">Formatting</button>
      </div>
      <input type="search" id="case-search" class="search-input" placeholder="Search ID, prompt, output, reason..." aria-label="Search cases">
    </div>
    <div class="case-list" id="case-list"></div>
  </section>

  <footer>Generated offline by EvalGate &middot; Zero external assets</footer>
</div>

<script id="eval-data" type="application/json">{safe_json}</script>
<script>
(function () {{
  const dataEl = document.getElementById("eval-data");
  const payload = JSON.parse(dataEl.textContent || "{{}}");
  const allCases = Array.isArray(payload.cases) ? payload.cases : [];
  const listEl = document.getElementById("case-list");
  const countEl = document.getElementById("case-count-label");
  const searchEl = document.getElementById("case-search");
  const filterBtns = Array.from(document.querySelectorAll(".filter-btn"));

  let activeFilter = "all";
  let query = "";

  function escHtml(s) {{
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }}

  function matchesFilter(c) {{
    if (activeFilter === "regression") return c.status === "regression";
    if (activeFilter === "improvement") return c.status === "improvement";
    if (activeFilter.startsWith("cat:")) {{
      const target = activeFilter.slice(4);
      return String(c.category || "").toLowerCase() === target;
    }}
    return true;
  }}

  function matchesQuery(c) {{
    if (!query) return true;
    const hay = [
      c.id,
      c.category,
      c.status,
      c.input,
      c.baseline_output,
      c.candidate_output,
      (c.candidate_failures || []).join(" "),
      (c.baseline_failures || []).join(" ")
    ].join(" ").toLowerCase();
    return hay.includes(query);
  }}

  function render() {{
    const filtered = allCases.filter((c) => matchesFilter(c) && matchesQuery(c));
    countEl.textContent = filtered.length + " of " + allCases.length + " cases shown";
    if (filtered.length === 0) {{
      listEl.innerHTML = '<div class="muted" style="padding:16px 4px;">No cases match the current filter.</div>';
      return;
    }}
    listEl.innerHTML = filtered.map((c, i) => {{
      const status = String(c.status || "pass");
      const badgeCls = "badge-" + (["regression","improvement","pass","fail"].includes(status) ? status : "pass");
      const latDelta = (Number(c.candidate_latency_ms || 0) - Number(c.baseline_latency_ms || 0));
      const latSign = latDelta > 0 ? "+" : "";
      const failures = (c.candidate_failures || []).length
        ? '<div class="detail-block"><div class="detail-label">Candidate Failure Reasons</div><ul class="failure-list">' +
          c.candidate_failures.map((f) => "<li>" + escHtml(f) + "</li>").join("") +
          "</ul></div>"
        : "";
      const expectedBlock = c.expected
        ? '<div class="detail-block"><div class="detail-label">Expected</div><pre class="code-box">' + escHtml(c.expected) + "</pre></div>"
        : "";
      const openByDefault = status === "regression" && i < 3 ? " open" : "";
      return (
        '<div class="case-item status-' + escHtml(status) + openByDefault + '">' +
          '<button type="button" class="case-summary">' +
            '<span class="case-left">' +
              '<span class="badge ' + badgeCls + '">' + escHtml(status) + '</span>' +
              '<span class="mono">' + escHtml(c.id) + '</span>' +
              '<span class="badge badge-cat">' + escHtml(c.category) + '</span>' +
            '</span>' +
            '<span class="mono muted">' +
              Math.round(Number(c.baseline_latency_ms || 0)) + ' ms &rarr; ' +
              Math.round(Number(c.candidate_latency_ms || 0)) + ' ms (' + latSign + Math.round(latDelta) + ' ms)' +
            '</span>' +
          '</button>' +
          '<div class="case-detail">' +
            '<div class="detail-block"><div class="detail-label">Prompt Input</div><pre class="code-box">' + escHtml(c.input) + '</pre></div>' +
            expectedBlock +
            failures +
            '<div class="detail-block diff-cols">' +
              '<div><div class="detail-label">Baseline Output (' + (c.baseline_passed ? "PASS" : "FAIL") + ')</div><pre class="code-box">' + escHtml(c.baseline_output) + '</pre></div>' +
              '<div><div class="detail-label">Candidate Output (' + (c.candidate_passed ? "PASS" : "FAIL") + ')</div><pre class="code-box">' + escHtml(c.candidate_output) + '</pre></div>' +
            '</div>' +
          '</div>' +
        '</div>'
      );
    }}).join("");

    listEl.querySelectorAll(".case-summary").forEach((btn) => {{
      btn.addEventListener("click", () => {{
        btn.parentElement.classList.toggle("open");
      }});
    }});
  }}

  filterBtns.forEach((btn) => {{
    btn.addEventListener("click", () => {{
      filterBtns.forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      activeFilter = btn.dataset.filter || "all";
      render();
    }});
  }});

  searchEl.addEventListener("input", () => {{
    query = (searchEl.value || "").trim().toLowerCase();
    render();
  }});

  render();
}})();
</script>
</body>
</html>
"""
