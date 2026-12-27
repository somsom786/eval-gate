"""Wait for local Strata Qwen4-35B-A3B server on port 8089 and run 3 full 30-case eval sweeps."""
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
BASE_URL = "http://127.0.0.1:8089/v1"
SUITE = ROOT / "suites" / "core_v1.jsonl"
ART = ROOT / "artifacts"
ART.mkdir(exist_ok=True)


def wait_for_server(timeout_s: int = 240) -> str:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{BASE_URL}/models", timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                models = data.get("data") or []
                if models:
                    mid = models[0].get("id") or "qwen4-35b-a3b"
                    print(f"[ready] server online, served model id: {mid}", flush=True)
                    return mid
        except Exception:
            pass
        time.sleep(3)
    raise RuntimeError("Timed out waiting for Strata server on port 8089")


def run_and_save(served_model: str, prompt_file: Path, out_name: str, label_prompt: str) -> dict:
    prompt_text = prompt_file.read_text(encoding="utf-8")
    client = OpenAICompatClient(
        base_url=BASE_URL,
        model=served_model,
        temperature=0.0,
        seed=42,
        max_tokens=512,
        timeout_s=120,
    )
    meta = {
        "model": "Qwen4-35B-A3B-Balanced",
        "served_model_id": "qwen4-35b-a3b-balanced",
        "runtime": "Strata local OpenAI-compatible server",
        "prompt_id": label_prompt,
        "suite": "suites/core_v1.jsonl",
        "base_url": BASE_URL,
        "temperature": 0.0,
        "seed": 42,
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "hardware_note": "NVIDIA GeForce RTX 4070 12GB (local)",
    }
    t0 = time.perf_counter()
    res = run_suite(SUITE, prompt_text, client, meta)
    dt = time.perf_counter() - t0
    out_path = ART / out_name
    out_path.write_text(json.dumps(res, indent=2), encoding="utf-8")
    s = res["summary"]
    failed = [c["id"] for c in res["cases"] if not c["passed"]]
    print(
        f"[done] {out_name} in {dt:.1f}s | pass={s['passed']}/{s['total']} ({s['pass_rate']*100:.1f}%) "
        f"| schema={s['schema_valid']}/{s['schema_total']} ({s['schema_valid_rate']*100:.1f}%) "
        f"| goodput={s['goodput_passed']}/{s['total']} ({s['goodput_rate']*100:.1f}%) "
        f"| p50={s['p50_latency_ms']:.0f}ms p95={s['p95_latency_ms']:.0f}ms | err={s['endpoint_errors']} | failed={failed}",
        flush=True,
    )
    return res


def main() -> None:
    served_model = wait_for_server()
    # Warmup call so first-token / CUDA graph init doesn't skew case 1
    warm = OpenAICompatClient(base_url=BASE_URL, model=served_model, temperature=0.0, seed=42, max_tokens=32, timeout_s=120)
    wres = warm.complete("Reply with JSON only.", 'Return {"ready": true}')
    print(f"[warmup] latency={wres.latency_ms:.0f}ms err={wres.error} out={wres.content[:80]!r}", flush=True)
    if wres.error:
        raise RuntimeError(f"Warmup failed: {wres.error}")

    run_and_save(served_model, ROOT / "prompts" / "support_v1.txt", "qwen4_35b_a3b_v1_run1.json", "support_v1 (run 1)")
    run_and_save(served_model, ROOT / "prompts" / "support_v1.txt", "qwen4_35b_a3b_v1_run2.json", "support_v1 (run 2)")
    run_and_save(served_model, ROOT / "prompts" / "support_v2_concise.txt", "qwen4_35b_a3b_v2_prompt.json", "support_v2_concise")


if __name__ == "__main__":
    main()
