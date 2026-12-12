"""Model provider abstraction, Ollama/local & external adapters, health probes, and orchestration."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import AppSettings
from app.core.exceptions import PolicyViolationError, ServiceUnavailableError, ValidationError

from .security import validate_provider_endpoint_url, validate_structured_ai_output

logger = logging.getLogger("clientvault.ai.models")


@dataclass(frozen=True)
class ModelHealthStatus:
    """Sanitized availability snapshot for a configured AI model provider."""

    provider_name: str
    configured: bool
    available: bool
    mode: str  # disabled | local | external
    model_names: tuple[str, ...]
    detail: str


@dataclass(frozen=True)
class ModelInvocationResult:
    """Structured inference result returned by a ModelProvider adapter."""

    provider_name: str
    model_name: str
    model_version: str
    parsed_json: dict[str, Any]
    latency_ms: int


class ModelProvider(Protocol):
    """Provider-independent structured inference interface."""

    provider_name: str

    def health_check(self) -> ModelHealthStatus: ...

    def generate_structured_json(
        self,
        *,
        task: str,
        model_name: str,
        system_prompt: str,
        user_content: str,
        timeout_seconds: float,
    ) -> ModelInvocationResult: ...


class DisabledModelProvider:
    """Safe default provider when no LLM inference runtime is configured or required."""

    provider_name = "disabled"

    def health_check(self) -> ModelHealthStatus:
        return ModelHealthStatus(
            provider_name="disabled",
            configured=False,
            available=False,
            mode="disabled",
            model_names=(),
            detail="LLM inference is disabled; deterministic parsers and validators operate cleanly",
        )

    def generate_structured_json(
        self,
        *,
        task: str,
        model_name: str,
        system_prompt: str,
        user_content: str,
        timeout_seconds: float,
    ) -> ModelInvocationResult:
        raise ServiceUnavailableError("No LLM model provider is configured for inference")


class OllamaModelProvider:
    """Adapter for local or approved Ollama-compatible HTTP APIs."""

    provider_name = "ollama"

    def __init__(
        self,
        *,
        base_url: str,
        allow_external: bool = False,
        max_retries: int = 2,
    ) -> None:
        self._base_url = validate_provider_endpoint_url(
            base_url, allow_external=allow_external, allow_loopback=True
        )
        self._max_retries = max_retries

    def health_check(self, *, timeout_seconds: float = 2.0) -> ModelHealthStatus:
        try:
            with httpx.Client(timeout=timeout_seconds) as client:
                resp = client.get(f"{self._base_url}/api/tags")
                resp.raise_for_status()
                body = resp.json()
                models = tuple(
                    str(m["name"])
                    for m in body.get("models", [])
                    if isinstance(m, dict) and m.get("name")
                )
                return ModelHealthStatus(
                    provider_name=self.provider_name,
                    configured=True,
                    available=True,
                    mode="local",
                    model_names=models,
                    detail="Ollama runtime reachable",
                )
        except Exception as exc:
            return ModelHealthStatus(
                provider_name=self.provider_name,
                configured=True,
                available=False,
                mode="local",
                model_names=(),
                detail=f"Ollama daemon unreachable ({type(exc).__name__})",
            )

    def generate_structured_json(
        self,
        *,
        task: str,
        model_name: str,
        system_prompt: str,
        user_content: str,
        timeout_seconds: float,
    ) -> ModelInvocationResult:
        payload = {
            "model": model_name,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        last_exc: Exception | None = None
        for _attempt in range(self._max_retries + 1):
            try:
                with httpx.Client(timeout=timeout_seconds) as client:
                    resp = client.post(f"{self._base_url}/api/chat", json=payload)
                    resp.raise_for_status()
                    data = resp.json()
                raw_msg = data.get("message", {}).get("content", "{}")
                parsed = json.loads(raw_msg)
                validated = validate_structured_ai_output(parsed)
                total_ns = int(data.get("total_duration") or 0)
                return ModelInvocationResult(
                    provider_name=self.provider_name,
                    model_name=model_name,
                    model_version=str(data.get("model") or model_name),
                    parsed_json=validated,
                    latency_ms=total_ns // 1_000_000,
                )
            except (PolicyViolationError, ValidationError):
                raise
            except Exception as exc:
                last_exc = exc
        raise ServiceUnavailableError(
            f"Ollama structured inference failed for task '{task}' ({type(last_exc).__name__})"
        )


class OpenAICompatibleModelProvider:
    """Explicit opt-in adapter for HTTPS external OpenAI-compatible inference APIs."""

    provider_name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        allow_external: bool,
        max_retries: int = 2,
    ) -> None:
        if not allow_external:
            raise PolicyViolationError(
                "External AI provider calls require explicit consent configuration"
            )
        self._base_url = validate_provider_endpoint_url(
            base_url, allow_external=True, allow_loopback=False
        )
        self._api_key = api_key
        self._max_retries = max_retries

    def health_check(self) -> ModelHealthStatus:
        return ModelHealthStatus(
            provider_name=self.provider_name,
            configured=True,
            available=True,
            mode="external",
            model_names=(),
            detail="External HTTPS provider configured with explicit opt-in",
        )

    def generate_structured_json(
        self,
        *,
        task: str,
        model_name: str,
        system_prompt: str,
        user_content: str,
        timeout_seconds: float,
    ) -> ModelInvocationResult:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model_name,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        last_exc: Exception | None = None
        for _ in range(self._max_retries + 1):
            try:
                with httpx.Client(timeout=timeout_seconds) as client:
                    resp = client.post(
                        f"{self._base_url}/v1/chat/completions",
                        headers=headers,
                        json=payload,
                    )
                    resp.raise_for_status()
                    data = resp.json()
                raw_msg = data["choices"][0]["message"]["content"]
                validated = validate_structured_ai_output(json.loads(raw_msg))
                return ModelInvocationResult(
                    provider_name=self.provider_name,
                    model_name=model_name,
                    model_version=str(data.get("model") or model_name),
                    parsed_json=validated,
                    latency_ms=0,
                )
            except (PolicyViolationError, ValidationError):
                raise
            except Exception as exc:
                last_exc = exc
        raise ServiceUnavailableError(
            f"External AI structured inference failed for task '{task}' ({type(last_exc).__name__})"
        )


def build_model_provider(settings: AppSettings) -> ModelProvider:
    """Build configured ModelProvider from validated AppSettings without logging secrets."""
    if settings.ai_provider == "ollama":
        return OllamaModelProvider(
            base_url=settings.ollama_base_url,
            allow_external=settings.ai_allow_external_provider,
            max_retries=settings.ai_max_retries,
        )
    if settings.ai_provider == "openai_compatible":
        if not settings.external_ai_base_url or settings.external_ai_api_key is None:
            raise ServiceUnavailableError(
                "External AI provider URL and API key are required when ai_provider='openai_compatible'"
            )
        return OpenAICompatibleModelProvider(
            base_url=settings.external_ai_base_url,
            api_key=settings.external_ai_api_key.get_secret_value(),
            allow_external=settings.ai_allow_external_provider,
            max_retries=settings.ai_max_retries,
        )
    return DisabledModelProvider()
