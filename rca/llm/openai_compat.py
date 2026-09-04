"""Any OpenAI-compatible chat endpoint.

Covers Ollama, llama.cpp's server, vLLM, LM Studio, and OpenRouter with one
implementation, because they all speak ``POST /v1/chat/completions``. Uses plain
httpx rather than a vendor SDK so the dependency footprint stays at zero.

This is the offline / zero-cost path: point it at a local Ollama and the whole
pipeline runs with no network egress at all, which matters when the evidence
includes production logs that are not allowed to leave the building.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

from ..core.errors import ProviderError
from .base import LLMProvider, LLMResponse, schema_instruction


class OpenAICompatProvider(LLMProvider):
    name = "openai_compat"
    enforces_schema = False
    metered = False  # local models are free; remote gateways bill on their own terms

    def __init__(
        self,
        model: str = "qwen2.5-coder:14b",
        max_output_tokens: int = 8000,
        base_url: str = "http://localhost:11434/v1",
        api_key_env: str = "OPENAI_COMPAT_API_KEY",
        timeout_s: int = 300,
    ) -> None:
        super().__init__(model, max_output_tokens)
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.timeout_s = timeout_s

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        key = os.environ.get(self.api_key_env)
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def complete(
        self,
        system: str,
        prompt: str,
        *,
        schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        body = prompt + (schema_instruction(schema) if schema else "")
        messages.append({"role": "user", "content": body})

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens or self.max_output_tokens,
            "temperature": 0.1,  # analysis, not prose: keep it near-deterministic
            "stream": False,
        }
        if schema:
            # Honoured by newer llama.cpp / vLLM builds, ignored elsewhere.
            payload["response_format"] = {"type": "json_object"}

        try:
            response = httpx.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=self._headers(),
                timeout=self.timeout_s,
            )
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as exc:
            raise ProviderError(
                f"{self.base_url} returned {exc.response.status_code}: "
                f"{exc.response.text[:300]}"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Could not reach {self.base_url}: {exc}",
                hint="Is the local model server running? Try `ollama serve`.",
            ) from exc

        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"Unexpected response shape from {self.base_url}: {data}") from exc

        usage = data.get("usage") or {}
        return LLMResponse(
            text=text,
            model=data.get("model", self.model),
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            stop_reason=str((data.get("choices") or [{}])[0].get("finish_reason") or ""),
        )

    def health(self) -> tuple[bool, str]:
        try:
            response = httpx.get(f"{self.base_url}/models", headers=self._headers(), timeout=15)
            response.raise_for_status()
            names = [m.get("id", "") for m in response.json().get("data", [])]
            if names and self.model not in names:
                return True, f"reachable, but '{self.model}' not in {len(names)} loaded models"
            return True, f"{self.base_url} reachable ({len(names)} models)"
        except Exception as exc:  # noqa: BLE001
            return False, f"{self.base_url} unreachable: {exc}"
