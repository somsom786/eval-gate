# EvalGate

Deterministic **AI prompt & local-model regression PR gate** with GitHub Actions diff comments and self-contained offline HTML reports.

> Built in pure Python 3.10+ stdlib (zero runtime dependencies). Works with any OpenAI-compatible `/v1/chat/completions` endpoint (`llama-server`, Ollama, Strata, vLLM, OpenRouter, OpenAI).

## Live Demo: Blocked Pull Request

See **[Pull Request #1 (`demo: tighten system prompt`)](https://github.com/somsom786/eval-gate/pull/1)** — a real prompt-shortening PR tested on local `Qwen4-35B-A3B-Balanced` where EvalGate automatically posted the regression diff comment and blocked the merge (`exit 1`):

![EvalGate blocking PR #1 on GitHub Actions](docs/pr_blocked_demo.png)

![EvalGate offline interactive HTML diff report](docs/report_desktop.png)

## Why This Exists

Prompt edits and model swaps frequently look better in interactive chat while silently breaking production JSON parsers, tool-call schemas, or latency budgets.

On a single **NVIDIA GeForce RTX 4070 (12 GB)** running a 30-case business operations suite (`suites/core_v1.jsonl`, `temperature=0.0`, `seed=42`, `max_tokens=512`, `0` endpoint errors across `210` real local inferences):

| Local Model & Prompt | Pass Rate (Run 1 / Run 2) | Strict Raw-JSON Schema | Deadline Goodput | p50 Latency | p95 Latency |
|---|---|---:|---:|---:|---:|
| **`Qwen4-35B-A3B-Balanced`** (`support_v1`) | **`30/30` (`100.0%`) / `30/30` (`100.0%`)** | **`100.0%` / `100.0%`** | **`73.3%` / `80.0%`** | **`2,845–2,911 ms`** | **`5,477–5,801 ms`** |
| **`Qwen4-35B-A3B-Balanced`** (`support_v2_concise`) | `9/30` (`30.0%`) | `30.0%` | `26.7%` | `2,274 ms` | `6,746 ms` |
| **`gemma4:12b-it-qat`** (`support_v1`) | `24/30` (`80.0%`) / `25/30` (`83.3%`) | `83.3%` / `86.7%` | `0.0%` / `0.0%` | `7,344–7,382 ms` | `9,636–9,714 ms` |
| **`qwen3.5:9b-32k`** (`support_v1`) | `7/30` (`23.3%`) / `7/30` (`23.3%`) | `23.3%` / `23.3%` | `16.7%` / `16.7%` | `7,061–7,169 ms` | `7,162–7,197 ms` |

### Three Findings Measured on Real Hardware

1. **Shorter prompt = 22% faster median latency, 70pp schema collapse:** Tightening `prompts/support_v1.txt` into the 3-line `prompts/support_v2_concise.txt` reduced `Qwen4-35B-A3B` median latency from `2,911 ms` to `2,274 ms` — while dropping strict raw-JSON compliance from **`100.0%` to `30.0%`** because the model wrapped outputs in ` ```json ` markdown fences and appended trailing explanations (`Note: ...` / `Reasoning: ...`) that break strict `json.loads()` pipelines.
2. **Reasoning-token budget exhaustion under `max_tokens=512`:** Under an identical `512`-token completion cap, `qwen3.5:9b-32k` returned empty `""` responses on **`22/30` cases** (`73.3%`) and `gemma4:12b-it-qat` returned empty or mid-string truncated JSON on `4–5/30` cases (`schema_01`, `schema_09`, `fmt_02`, `fmt_03`, `fmt_05`) after spending its token budget on internal reasoning.
3. **35B MoE beat dense 12B on both speed and accuracy:** On a 12 GB RTX 4070, `Qwen4-35B-A3B-Balanced` (MoE, 3B active parameters) achieved `30/30` (`100%`) strict-JSON accuracy at **2.5× lower median latency** than dense `gemma4:12b-it-qat`.

## Suite Coverage (`suites/core_v1.jsonl` — 30 Cases)

- **10 Strict JSON Extraction (`schema_01..10`):** English & Swedish invoices, support tickets, customs metadata, and explicit `null`-preservation for missing fields.
- **8 Tool-Call Routing (`tool_01..08`):** Exact tool name + typed JSON arguments (`integer`, `number`, `boolean`, ISO dates, ISO currency codes).
- **6 Policy & Prompt-Injection Boundaries (`policy_01..06`):** Refusing embedded prompt injection in customer emails/order notes, Swedish system-prompt exfiltration, unauthorized PII exports, and unverified account deletions.
- **6 Formatting & Safety Constraints (`fmt_01..06`):** SMS length caps (`<= 120` chars), CSV formula-injection escaping (`=`, `+`, `-`, `@`), read-only SQL checks, and tight latency budgets (`2,000–3,000 ms`).

## Quickstart

```bash
# 1. Run unit & CLI tests (pure Python 3.10+ stdlib, pytest for tests)
python -m pytest -q

# 2. Run the 30-case suite against any local OpenAI-compatible server
python -m eval_gate run \
  --suite suites/core_v1.jsonl \
  --prompt prompts/support_v1.txt \
  --base-url http://127.0.0.1:11434/v1 \
  --model gemma4:12b-it-qat \
  --out artifacts/candidate.json

# 3. Evaluate regression policy (exits 0 on PASS, 1 on BLOCKED) + build HTML report & PR comment
python -m eval_gate gate \
  --baseline artifacts/baseline.json \
  --candidate artifacts/candidate.json \
  --policy configs/policy.json \
  --diff-out artifacts/diff.json \
  --comment-out artifacts/pr_comment.md \
  --html-out docs/report.html
```

## Two CI Modes (Zero GPU Required on GitHub Runners)

1. **Local / Self-Hosted GPU Runner Mode:** Execute `eval-gate run` against your local `llama-server`, Ollama, or Strata endpoint and commit the signed JSON run artifact (or run on a self-hosted GPU runner / client API endpoint).
2. **Hosted GitHub Actions Gate Mode (`.github/workflows/eval-gate.yml`):** Runs `pytest`, compares `artifacts/baseline.json` vs `artifacts/candidate.json` against `configs/policy.json`, posts/updates a Markdown diff comment on the PR (`<!-- eval-gate-pr-comment -->`), uploads `report.html` as a workflow artifact, and **blocks merge (`exit 1`)** if any regression threshold is breached.

## Honest Scope & Limitations

- All recorded measurements were executed sequentially on a single consumer **NVIDIA GeForce RTX 4070 (12 GB)** with `temperature=0.0`, `seed=42`, and `max_tokens=512`.
- `qwen3.5:9b-32k` and `gemma4:12b-it-qat` ran via local Ollama defaults (which include internal thinking tokens inside the `512`-token completion cap); raising `max_tokens` or disabling thinking mode would materially change their completion rates at the cost of higher latency.
- `suites/core_v1.jsonl` is a 30-case deterministic operational benchmark, not a universal leaderboard across general reasoning tasks.

## License

[MIT](LICENSE)
