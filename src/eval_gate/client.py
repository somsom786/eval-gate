"""OpenAI-compatible HTTP client (pure stdlib) and deterministic MockClient."""

from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINK_RE = re.compile(r"<think>.*$", re.IGNORECASE | re.DOTALL)


def strip_think_tags(text: str) -> tuple[str, bool]:
    """Strip ``<think>...</think>`` reasoning blocks emitted by local models.

    Returns ``(cleaned_text, had_think_tags)``.
    """
    if not text:
        return "", False

    had_think = False
    cleaned = text

    if _THINK_BLOCK_RE.search(cleaned):
        cleaned = _THINK_BLOCK_RE.sub("", cleaned)
        had_think = True

    if _UNCLOSED_THINK_RE.search(cleaned):
        cleaned = _UNCLOSED_THINK_RE.sub("", cleaned)
        had_think = True

    return cleaned.strip(), had_think


@dataclass
class CompletionResult:
    """Normalized response from a chat-completion call."""

    content: str
    latency_ms: float
    completion_tokens: int
    error: str | None = None
    had_think_tags: bool = False


class OpenAICompatClient:
    """Minimal pure-stdlib client for OpenAI-compatible ``/chat/completions`` endpoints.

    Designed for local ``llama-server``, Ollama, vLLM, and hosted OpenAI-compatible APIs.
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "not-needed",
        timeout_s: float = 120.0,
        temperature: float = 0.0,
        seed: int | None = 42,
        max_tokens: int = 512,
        extra_body: dict[str, Any] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_s = float(timeout_s)
        self.temperature = float(temperature)
        self.seed = seed
        self.max_tokens = int(max_tokens)
        self.extra_body = dict(extra_body) if extra_body else {}

    def _build_request(self, system_prompt: str, user_prompt: str) -> urllib.request.Request:
        url = f"{self.base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if self.seed is not None:
            payload["seed"] = self.seed
        if self.extra_body:
            payload.update(self.extra_body)

        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        return urllib.request.Request(url, data=body, headers=headers, method="POST")

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        case_id: str | None = None,
    ) -> CompletionResult:
        """Send a chat completion request, retrying once on transient connection reset."""
        del case_id  # unused for live HTTP calls
        req = self._build_request(system_prompt, user_prompt)
        start = time.perf_counter()

        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    raw_bytes = resp.read()
                latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
                return self._parse_response(raw_bytes, latency_ms)
            except urllib.error.HTTPError as exc:
                latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", errors="replace").strip()[:300]
                except Exception:
                    detail = str(exc.reason)
                return CompletionResult(
                    content="",
                    latency_ms=latency_ms,
                    completion_tokens=0,
                    error=f"HTTP {exc.code}: {detail or exc.reason}",
                )
            except (
                ConnectionResetError,
                http.client.RemoteDisconnected,
                TimeoutError,
                urllib.error.URLError,
                OSError,
            ) as exc:
                last_exc = exc
                if attempt == 0:
                    time.sleep(0.1)
                    continue
                latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
                return CompletionResult(
                    content="",
                    latency_ms=latency_ms,
                    completion_tokens=0,
                    error=f"Connection error: {last_exc}",
                )

        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return CompletionResult(
            content="",
            latency_ms=latency_ms,
            completion_tokens=0,
            error=f"Connection error: {last_exc}",
        )

    @staticmethod
    def _parse_response(raw_bytes: bytes, latency_ms: float) -> CompletionResult:
        try:
            data = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            return CompletionResult(
                content="",
                latency_ms=latency_ms,
                completion_tokens=0,
                error=f"Invalid JSON response: {exc}",
            )

        if not isinstance(data, dict):
            return CompletionResult(
                content="",
                latency_ms=latency_ms,
                completion_tokens=0,
                error="Invalid response payload: expected JSON object",
            )

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return CompletionResult(
                content="",
                latency_ms=latency_ms,
                completion_tokens=0,
                error="Invalid response payload: missing choices",
            )

        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        raw_content = ""
        if isinstance(message, dict) and isinstance(message.get("content"), str):
            raw_content = message["content"]

        cleaned, had_think = strip_think_tags(raw_content)

        usage = data.get("usage")
        completion_tokens = 0
        if isinstance(usage, dict) and isinstance(usage.get("completion_tokens"), int):
            completion_tokens = usage["completion_tokens"]

        return CompletionResult(
            content=cleaned,
            latency_ms=latency_ms,
            completion_tokens=completion_tokens,
            error=None,
            had_think_tags=had_think,
        )


class MockClient:
    """Deterministic in-memory client for unit tests and offline dry runs.

    ``responses`` may be keyed by ``case_id`` or by ``user_prompt``.
    """

    def __init__(
        self,
        responses: dict[str, str],
        default_latency_ms: float = 120.0,
        latencies: dict[str, float] | None = None,
        errors: dict[str, str] | None = None,
        default_response: str = "{}",
    ) -> None:
        self.responses = dict(responses)
        self.default_latency_ms = float(default_latency_ms)
        self.latencies = dict(latencies) if latencies else {}
        self.errors = dict(errors) if errors else {}
        self.default_response = default_response

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        case_id: str | None = None,
    ) -> CompletionResult:
        del system_prompt
        key = case_id if (case_id is not None and case_id in self.errors) else user_prompt
        if key in self.errors:
            latency = self.latencies.get(
                case_id or "",
                self.latencies.get(user_prompt, self.default_latency_ms),
            )
            return CompletionResult(
                content="",
                latency_ms=round(float(latency), 2),
                completion_tokens=0,
                error=self.errors[key],
            )

        if case_id is not None and case_id in self.responses:
            raw = self.responses[case_id]
        elif user_prompt in self.responses:
            raw = self.responses[user_prompt]
        else:
            raw = self.default_response

        cleaned, had_think = strip_think_tags(raw)
        latency = self.latencies.get(
            case_id or "",
            self.latencies.get(user_prompt, self.default_latency_ms),
        )
        tokens = max(1, len(cleaned.split())) if cleaned else 0
        return CompletionResult(
            content=cleaned,
            latency_ms=round(float(latency), 2),
            completion_tokens=tokens,
            error=None,
            had_think_tags=had_think,
        )
