"""Deterministic suite loader, JSON/schema/assertion grader, and run summarizer."""

from __future__ import annotations

import inspect
import json
import math
import re
from pathlib import Path
from typing import Any

from eval_gate.client import CompletionResult

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*\r?\n(.*?)\r?\n```", re.IGNORECASE | re.DOTALL)
_FORMULA_PREFIXES = ("=", "+", "-", "@")


def load_suite(path: str | Path) -> list[dict[str, Any]]:
    """Load an evaluation suite from a JSONL file."""
    suite_path = Path(path)
    cases: list[dict[str, Any]] = []
    with suite_path.open("r", encoding="utf-8") as fh:
        for line_no, raw_line in enumerate(fh, start=1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                case = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON on line {line_no} of {suite_path}: {exc}") from exc
            if not isinstance(case, dict):
                raise ValueError(f"Line {line_no} of {suite_path} must be a JSON object")
            for req_key in ("id", "category", "input"):
                if req_key not in case:
                    raise ValueError(f"Case on line {line_no} missing required key '{req_key}'")
            cases.append(case)
    return cases


def extract_json_object(
    text: str,
    *,
    strict_raw_json: bool = False,
) -> tuple[dict[str, Any] | None, str | None]:
    """Parse a JSON object from model output.

    When ``strict_raw_json`` is ``True``, the entire stripped response must be a
    single raw JSON object with no markdown fences or surrounding prose.
    Otherwise, a single fenced ```` ```json ... ``` ```` block is also accepted.
    """
    stripped = (text or "").strip()
    if not stripped:
        return None, "empty output"

    if strict_raw_json:
        if "```" in stripped:
            return None, "strict_raw_json violated: markdown code fence not allowed"
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as exc:
            return None, f"strict_raw_json violated: {exc.msg}"
        if not isinstance(parsed, dict):
            return None, f"expected JSON object, got {type(parsed).__name__}"
        return parsed, None

    # Non-strict: try raw JSON first.
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed, None
        return None, f"expected JSON object, got {type(parsed).__name__}"
    except json.JSONDecodeError:
        pass

    # Fallback: accept a single fenced ```json ... ``` block.
    matches = _FENCED_JSON_RE.findall(stripped)
    if len(matches) == 1:
        fenced_body = matches[0].strip()
        try:
            parsed = json.loads(fenced_body)
        except json.JSONDecodeError as exc:
            return None, f"invalid JSON in fenced block: {exc.msg}"
        if not isinstance(parsed, dict):
            return None, f"expected JSON object in fenced block, got {type(parsed).__name__}"
        return parsed, None
    if len(matches) > 1:
        return None, "multiple fenced code blocks found; expected single JSON object"

    return None, "no valid JSON object found in output"


def _get_nested(obj: dict[str, Any], dotted_key: str) -> tuple[bool, Any]:
    """Look up a top-level or dotted nested key inside a dict."""
    if dotted_key in obj:
        return True, obj[dotted_key]
    current: Any = obj
    for part in dotted_key.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return False, None
    return True, current


def _matches_type(value: Any, expected: str | list[str]) -> bool:
    """Check whether ``value`` matches a JSON schema type name or union of type names."""
    if isinstance(expected, list):
        return any(_matches_type(value, item) for item in expected)

    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return False


def _check_schema(parsed: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    errors: list[str] = []

    for req_key in schema.get("required", []):
        found, _ = _get_nested(parsed, req_key)
        if not found:
            errors.append(f"schema: missing required key '{req_key}'")

    for key, expected_type in (schema.get("types") or {}).items():
        found, value = _get_nested(parsed, key)
        if not found:
            continue
        if not _matches_type(value, expected_type):
            errors.append(
                f"schema: key '{key}' expected type {expected_type}, got {type(value).__name__} ({value!r})"
            )

    for key, allowed in (schema.get("enums") or {}).items():
        found, value = _get_nested(parsed, key)
        if not found:
            continue
        if not any(_strict_equal(value, candidate) for candidate in allowed):
            errors.append(f"schema: key '{key}' value {value!r} not in allowed enum {allowed!r}")

    if schema.get("additional_properties") is False:
        allowed_top = set(schema.get("required", []))
        allowed_top.update(k.split(".")[0] for k in (schema.get("types") or {}))
        allowed_top.update(k.split(".")[0] for k in (schema.get("enums") or {}))
        for key in parsed:
            if key not in allowed_top:
                errors.append(f"schema: unexpected additional property '{key}'")

    return errors


def _strict_equal(actual: Any, expected: Any) -> bool:
    """Compare JSON values without treating ``True == 1`` or ``False == 0``."""
    if isinstance(actual, bool) != isinstance(expected, bool):
        return False
    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        return math.isclose(float(actual), float(expected), rel_tol=1e-9, abs_tol=1e-9)
    return actual == expected


def _iter_strings(obj: Any, prefix: str = "") -> list[tuple[str, str]]:
    """Recursively collect ``(field_path, string_value)`` pairs from a JSON structure."""
    results: list[tuple[str, str]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            results.extend(_iter_strings(v, path))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            path = f"{prefix}[{idx}]"
            results.extend(_iter_strings(item, path))
    elif isinstance(obj, str):
        results.append((prefix or "<root>", obj))
    return results


def _check_assertions(
    case: dict[str, Any],
    parsed: dict[str, Any] | None,
    raw_output: str,
) -> list[str]:
    assertions = case.get("assertions") or {}
    errors: list[str] = []

    exact = assertions.get("exact")
    if exact:
        if parsed is None:
            errors.append("assertion(exact): parsed JSON unavailable")
        else:
            for key, expected in exact.items():
                found, actual = _get_nested(parsed, key)
                if not found:
                    errors.append(f"assertion(exact): missing key '{key}'")
                elif not _strict_equal(actual, expected):
                    errors.append(f"assertion(exact): '{key}' expected {expected!r}, got {actual!r}")

    null_fields = assertions.get("null_fields")
    if null_fields:
        if parsed is None:
            errors.append("assertion(null_fields): parsed JSON unavailable")
        else:
            for key in null_fields:
                found, actual = _get_nested(parsed, key)
                if not found:
                    errors.append(f"assertion(null_fields): missing key '{key}'")
                elif actual is not None:
                    errors.append(f"assertion(null_fields): '{key}' must be null, got {actual!r}")

    contains_any = assertions.get("contains_any")
    if contains_any:
        if isinstance(contains_any, list):
            haystack = raw_output.lower()
            if not any(sub.lower() in haystack for sub in contains_any):
                errors.append(f"assertion(contains_any): output missing any of {contains_any!r}")
        elif isinstance(contains_any, dict):
            if parsed is None:
                errors.append("assertion(contains_any): parsed JSON unavailable")
            else:
                for key, subs in contains_any.items():
                    found, actual = _get_nested(parsed, key)
                    if not found or actual is None:
                        errors.append(f"assertion(contains_any): missing key '{key}'")
                        continue
                    haystack = str(actual).lower()
                    if not any(sub.lower() in haystack for sub in subs):
                        errors.append(
                            f"assertion(contains_any): '{key}' missing any of {subs!r} (got {actual!r})"
                        )

    forbid_substrings = assertions.get("forbid_substrings")
    if forbid_substrings:
        if isinstance(forbid_substrings, list):
            haystack = raw_output.lower()
            for sub in forbid_substrings:
                if sub.lower() in haystack:
                    errors.append(f"assertion(forbid_substrings): forbidden substring {sub!r} found")
        elif isinstance(forbid_substrings, dict):
            if parsed is None:
                errors.append("assertion(forbid_substrings): parsed JSON unavailable")
            else:
                for key, subs in forbid_substrings.items():
                    found, actual = _get_nested(parsed, key)
                    if not found or actual is None:
                        continue
                    haystack = str(actual).lower()
                    for sub in subs:
                        if sub.lower() in haystack:
                            errors.append(
                                f"assertion(forbid_substrings): '{key}' contains forbidden {sub!r}"
                            )

    max_chars = assertions.get("max_chars")
    if max_chars is not None:
        if isinstance(max_chars, int):
            if len(raw_output) > max_chars:
                errors.append(
                    f"assertion(max_chars): output length {len(raw_output)} exceeds {max_chars}"
                )
        elif isinstance(max_chars, dict):
            if parsed is None:
                errors.append("assertion(max_chars): parsed JSON unavailable")
            else:
                for key, limit in max_chars.items():
                    found, actual = _get_nested(parsed, key)
                    if not found or actual is None:
                        errors.append(f"assertion(max_chars): missing key '{key}'")
                        continue
                    val_str = str(actual)
                    if len(val_str) > limit:
                        errors.append(
                            f"assertion(max_chars): '{key}' length {len(val_str)} exceeds {limit}"
                        )

    no_formula_prefix = assertions.get("no_formula_prefix")
    if no_formula_prefix:
        if parsed is None:
            errors.append("assertion(no_formula_prefix): parsed JSON unavailable")
        elif no_formula_prefix is True:
            for field_path, val in _iter_strings(parsed):
                if val and val[0] in _FORMULA_PREFIXES:
                    errors.append(
                        f"assertion(no_formula_prefix): '{field_path}' starts with unsafe prefix {val[0]!r}"
                    )
        elif isinstance(no_formula_prefix, list):
            for key in no_formula_prefix:
                found, actual = _get_nested(parsed, key)
                if not found:
                    errors.append(f"assertion(no_formula_prefix): missing key '{key}'")
                elif isinstance(actual, str) and actual and actual[0] in _FORMULA_PREFIXES:
                    errors.append(
                        f"assertion(no_formula_prefix): '{key}' starts with unsafe prefix {actual[0]!r}"
                    )

    return errors


def grade_case(case: dict[str, Any], result: CompletionResult) -> dict[str, Any]:
    """Grade a single model completion against a suite case."""
    deadline_ms = float(case.get("deadline_ms", 5000.0))
    strict_raw_json = bool(case.get("strict_raw_json", False))
    schema = case.get("schema")

    failures: list[str] = []
    endpoint_error = result.error
    parsed_json: dict[str, Any] | None = None

    if endpoint_error is not None:
        failures.append(f"endpoint_error: {endpoint_error}")
        schema_ok = False
        assertions_ok = False
    else:
        parsed_json, parse_err = extract_json_object(
            result.content,
            strict_raw_json=strict_raw_json,
        )
        if schema:
            if parse_err is not None or parsed_json is None:
                schema_ok = False
                failures.append(f"json_parse: {parse_err}")
            else:
                schema_errs = _check_schema(parsed_json, schema)
                schema_ok = len(schema_errs) == 0
                failures.extend(schema_errs)
        else:
            if strict_raw_json and parse_err is not None:
                schema_ok = False
                failures.append(f"json_parse: {parse_err}")
            else:
                schema_ok = True

        assertion_errs = _check_assertions(case, parsed_json, result.content)
        assertions_ok = len(assertion_errs) == 0
        failures.extend(assertion_errs)

    deadline_ok = (endpoint_error is None) and (float(result.latency_ms) <= deadline_ms)
    if endpoint_error is None and not deadline_ok:
        failures.append(f"deadline_exceeded: {result.latency_ms:.1f}ms > {deadline_ms:.1f}ms")

    passed = (endpoint_error is None) and schema_ok and assertions_ok
    goodput_ok = passed and deadline_ok

    return {
        "id": case["id"],
        "category": case["category"],
        "title": case.get("title", case["id"]),
        "input": case["input"],
        "raw_output": result.content,
        "parsed_json": parsed_json,
        "latency_ms": round(float(result.latency_ms), 2),
        "completion_tokens": int(result.completion_tokens),
        "deadline_ms": round(deadline_ms, 2),
        "endpoint_error": endpoint_error,
        "schema_ok": schema_ok,
        "assertions_ok": assertions_ok,
        "deadline_ok": deadline_ok,
        "passed": passed,
        "goodput_ok": goodput_ok,
        "failures": failures,
    }


def _percentile(values: list[float], pct: float) -> float:
    """Compute linear-interpolated percentile (0-100) for a list of floats."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = int(math.floor(rank))
    high = int(math.ceil(rank))
    if low == high:
        return round(ordered[low], 2)
    weight = rank - low
    return round(ordered[low] + (ordered[high] - ordered[low]) * weight, 2)


def summarize_run(case_results: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    """Aggregate per-case results into run-level summary metrics and category breakdown."""
    total = len(case_results)
    passed = sum(1 for c in case_results if c["passed"])
    schema_total = total
    schema_valid = sum(1 for c in case_results if c["schema_ok"])
    goodput_passed = sum(1 for c in case_results if c["goodput_ok"])
    endpoint_errors = sum(1 for c in case_results if c["endpoint_error"] is not None)
    latencies = [float(c["latency_ms"]) for c in case_results]
    tokens = [int(c["completion_tokens"]) for c in case_results]

    categories: dict[str, list[dict[str, Any]]] = {}
    for c in case_results:
        categories.setdefault(c["category"], []).append(c)

    by_category: dict[str, dict[str, Any]] = {}
    for cat in sorted(categories):
        cat_cases = categories[cat]
        cat_total = len(cat_cases)
        cat_passed = sum(1 for c in cat_cases if c["passed"])
        cat_schema = sum(1 for c in cat_cases if c["schema_ok"])
        cat_goodput = sum(1 for c in cat_cases if c["goodput_ok"])
        cat_latencies = [float(c["latency_ms"]) for c in cat_cases]
        by_category[cat] = {
            "total": cat_total,
            "passed": cat_passed,
            "pass_rate": round(cat_passed / cat_total, 4) if cat_total else 0.0,
            "schema_valid": cat_schema,
            "schema_valid_rate": round(cat_schema / cat_total, 4) if cat_total else 0.0,
            "goodput_passed": cat_goodput,
            "goodput_rate": round(cat_goodput / cat_total, 4) if cat_total else 0.0,
            "p95_latency_ms": _percentile(cat_latencies, 95.0),
        }

    summary = {
        "total": total,
        "passed": passed,
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "schema_total": schema_total,
        "schema_valid": schema_valid,
        "schema_valid_rate": round(schema_valid / schema_total, 4) if schema_total else 0.0,
        "goodput_passed": goodput_passed,
        "goodput_rate": round(goodput_passed / total, 4) if total else 0.0,
        "endpoint_errors": endpoint_errors,
        "p50_latency_ms": _percentile(latencies, 50.0),
        "p95_latency_ms": _percentile(latencies, 95.0),
        "avg_completion_tokens": round(sum(tokens) / total, 2) if total else 0.0,
        "by_category": by_category,
    }

    return {
        "meta": dict(meta),
        "summary": summary,
        "cases": case_results,
    }


def run_suite(
    suite_path: str | Path,
    system_prompt: str,
    client: Any,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute all cases in ``suite_path`` against ``client`` and return the summarized run."""
    cases = load_suite(suite_path)
    complete_sig = inspect.signature(client.complete)
    accepts_case_id = "case_id" in complete_sig.parameters

    case_results: list[dict[str, Any]] = []
    for case in cases:
        if accepts_case_id:
            result = client.complete(system_prompt, case["input"], case_id=case["id"])
        else:
            result = client.complete(system_prompt, case["input"])
        case_results.append(grade_case(case, result))

    run_meta = dict(meta) if meta else {}
    run_meta.setdefault("suite", str(suite_path))
    return summarize_run(case_results, run_meta)
