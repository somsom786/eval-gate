"""Run deterministic 30-case EvalGate benchmarks against local Windows Ollama models."""
import json
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from eval_gate.client import OpenAICompatClient
from eval_gate.grader import run_suite

ROOT = Path(__file__).resolve().parents[1]
BASE_URL = "http://127.0.0.1:11434/v1"
SUITE = ROOT / "suites" / "core_v1.jsonl"
PROMPT_V1 = (ROOT / "prompts" / "support_v1.txt").read_text(encoding="utf-8")
ART = ROOT / "artifacts"
ART.mkdir(exist_ok=True)


def run_model(ollama_model: str, display_name: str, out_name: str, run_label: str) -> None:
    client = OpenAICompatClient(
        base_url=BASE_URL,
        model=ollama_model,
        temperature=0.0,
        seed=42,
        max_tokens=512,
        timeout_s=120,
    )
    # Warmup call so model load into VRAM is excluded from Case #1 latency
    wres = client.complete("Reply with JSON only.", 'Return {"ready": true}')
    print(f"[warmup {display_name}] latency={wres.latency_ms:.0f}ms err={wres.error} out={wres.content[:80]!r}", flush=True)
    if wres.error:
        raise RuntimeError(f"Warmup failed for {ollama_model}: {wres.error}")

    meta = {
        "model": display_name,
        "served_model_id": ollama_model,
        "runtime": "Ollama local OpenAI-compatible server",
        "prompt_id": run_label,
        "suite": "suites/core_v1.jsonl",
        "base_url": BASE_URL,
        "temperature": 0.0,
        "seed": 42,
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "hardware_note": "NVIDIA GeForce RTX 4070 12GB (local)",
    }
    t0 = time.perf_counter()
    res = run_suite(SUITE, PROMPT_V1, client, meta)
    dt = time.perf_counter() - t0
    (ART / out_name).write_text(json.dumps(res, indent=2), encoding="utf-8")
    s = res["summary"]
    failed = [c["id"] for c in res["cases"] if not c["passed"]]
    print(
        f"[done] {out_name} in {dt:.1f}s | pass={s['passed']}/{s['total']} ({s['pass_rate']*100:.1f}%) "
        f"| schema={s['schema_valid']}/{s['schema_total']} ({s['schema_valid_rate']*100:.1f}%) "
        f"| goodput={s['goodput_passed']}/{s['total']} ({s['goodput_rate']*100:.1f}%) "
        f"| p50={s['p50_latency_ms']:.0f}ms p95={s['p95_latency_ms']:.0f}ms | err={s['endpoint_errors']} | failed={failed}",
        flush=True,
    )


def main() -> None:
    run_model("gemma4:12b-it-qat", "gemma4:12b-it-qat", "gemma4_12b_v1_run1.json", "support_v1 (run 1)")
    run_model("gemma4:12b-it-qat", "gemma4:12b-it-qat", "gemma4_12b_v1_run2.json", "support_v1 (run 2)")
    run_model("forge-qwen3.5-9b-32k:latest", "qwen3.5:9b-32k", "qwen35_9b_v1_run1.json", "support_v1 (run 1)")
    run_model("forge-qwen3.5-9b-32k:latest", "qwen3.5:9b-32k", "qwen35_9b_v1_run2.json", "support_v1 (run 2)")


if __name__ == "__main__":
    main()
