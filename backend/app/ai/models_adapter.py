"""Model provider abstraction, External LLM APIs (OpenAI/Anthropic), optional Ollama, and resilience controls."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

import httpx

from app.core.config import AppSettings
from app.core.exceptions import PolicyViolationError, ServiceUnavailableError, ValidationError
from app.core.logging import redact_string

from .security import validate_provider_endpoint_url, validate_structured_ai_output

logger = logging.getLogger("clientvault.ai.models")

_SECRET_TOKEN_RE = re.compile(r"\b(?:sk-ant-|sk-proj-|sk-)[A-Za-z0-9_-]{12,}\b")
_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class ModelUsageMetrics:
    """Token consumption and estimated inference cost (USD) for an LLM call."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0


@dataclass(frozen=True)
class ModelHealthStatus:
    """Sanitized availability snapshot for a configured AI model provider."""

    provider_name: str
    configured: bool
    available: bool
    mode: str  # disabled | local | external | hybrid_fallback
    model_names: tuple[str, ...]
    detail: str
    circuit_state: str = "closed"


@dataclass(frozen=True)
class ModelInvocationResult:
    """Structured inference result returned by a ModelProvider adapter."""

    provider_name: str
    model_name: str
    model_version: str
    parsed_json: dict[str, Any]
    latency_ms: int
    usage: ModelUsageMetrics = field(default_factory=ModelUsageMetrics)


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


class CircuitBreaker:
    """Thread-safe consecutive-failure circuit breaker for external/local AI providers."""

    def __init__(self, *, failure_threshold: int = 3, cooldown_seconds: float = 60.0) -> None:
        self._failure_threshold = max(1, failure_threshold)
        self._cooldown_seconds = max(1.0, cooldown_seconds)
        self._lock = threading.Lock()
        self._consecutive_failures = 0
        self._opened_at: float | None = None

    @property
    def state(self) -> str:
        with self._lock:
            if self._opened_at is None:
                return "closed"
            if (time.monotonic() - self._opened_at) >= self._cooldown_seconds:
                return "half_open"
            return "open"

    def allow_request(self) -> bool:
        return self.state != "open"

    def record_success(self) -> None:
        with self._lock:
            self._consecutive_failures = 0
            self._opened_at = None

    def record_failure(self) -> None:
        with self._lock:
            self._consecutive_failures += 1
            if self._consecutive_failures >= self._failure_threshold:
                self._opened_at = time.monotonic()


def minimize_prompt_content(raw_content: str, *, max_chars: int = 60_000) -> str:
    """Apply data minimization and secret scrubbing before sending text to an LLM."""
    bounded = raw_content[:max_chars]
    scrubbed = redact_string(bounded)
    return _SECRET_TOKEN_RE.sub("[REDACTED_API_KEY]", scrubbed)


def parse_structured_json_text(raw_text: str) -> dict[str, Any]:
    """Parse strict JSON object from provider text (stripping optional markdown fences)."""
    candidate = raw_text.strip()
    fence_match = _JSON_FENCE_RE.match(candidate)
    if fence_match:
        candidate = fence_match.group(1).strip()
    parsed = json.loads(candidate)
    return validate_structured_ai_output(parsed)


def estimate_token_cost_usd(
    *,
    prompt_tokens: int,
    completion_tokens: int,
    input_cost_per_1m: float,
    output_cost_per_1m: float,
) -> float:
    """Compute bounded USD inference cost estimate from token counts and configured rates."""
    cost = (
        (max(0, prompt_tokens) * max(0.0, input_cost_per_1m))
        + (max(0, completion_tokens) * max(0.0, output_cost_per_1m))
    ) / 1_000_000.0
    return round(cost, 8)


def _retry_delay_seconds(
    attempt: int,
    *,
    base_delay: float = 0.5,
    max_delay: float = 8.0,
    retry_after_header: str | None = None,
) -> float:
    if retry_after_header:
        try:
            parsed = float(retry_after_header.strip())
            if parsed > 0:
                return min(max_delay, parsed)
        except ValueError:
            pass
    return min(max_delay, base_delay * (2 ** attempt))


def _execute_resilient_json_call(
    *,
    provider_name: str,
    task: str,
    max_retries: int,
    circuit_breaker: CircuitBreaker,
    sleep_fn: Callable[[float], None],
    call_fn: Callable[[], ModelInvocationResult],
) -> ModelInvocationResult:
    """Shared bounded-backoff, rate-limit, auth-error, and circuit-breaker execution helper."""
    if not circuit_breaker.allow_request():
        raise ServiceUnavailableError(
            f"AI provider '{provider_name}' circuit breaker is open; failing fast for task '{task}'"
        )

    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            result = call_fn()
            circuit_breaker.record_success()
            return result
        except (PolicyViolationError, ValidationError):
            raise
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            if status_code in (401, 403):
                circuit_breaker.record_failure()
                raise ServiceUnavailableError(
                    f"External AI provider '{provider_name}' rejected API credentials (HTTP {status_code})"
                ) from exc
            if status_code == 400:
                raise ValidationError(
                    f"External AI provider '{provider_name}' rejected request payload (HTTP 400)"
                ) from exc
            last_exc = exc
            if status_code in (429, 500, 502, 503, 504) and attempt < max_retries:
                delay = _retry_delay_seconds(
                    attempt,
                    retry_after_header=exc.response.headers.get("Retry-After"),
                )
                logger.warning(
                    "AI provider '%s' HTTP %s on task '%s' (attempt %s/%s); backing off %.2fs",
                    provider_name,
                    status_code,
                    task,
                    attempt + 1,
                    max_retries + 1,
                    delay,
                )
                sleep_fn(delay)
                continue
        except (httpx.TimeoutException, httpx.TransportError, json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as exc:
            last_exc = exc
            if attempt < max_retries:
                delay = _retry_delay_seconds(attempt)
                logger.warning(
                    "AI provider '%s' transient failure (%s) on task '%s' (attempt %s/%s); retrying in %.2fs",
                    provider_name,
                    type(exc).__name__,
                    task,
                    attempt + 1,
                    max_retries + 1,
                    delay,
                )
                sleep_fn(delay)
                continue

    circuit_breaker.record_failure()
    raise ServiceUnavailableError(
        f"AI provider '{provider_name}' structured inference failed for task '{task}' ({type(last_exc).__name__})"
    )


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
    """Optional adapter for local or approved Ollama-compatible HTTP APIs."""

    provider_name = "ollama"

    def __init__(
        self,
        *,
        base_url: str,
        allow_external: bool = False,
        max_retries: int = 2,
        max_input_chars: int = 60_000,
    ) -> None:
        self._base_url = validate_provider_endpoint_url(
            base_url, allow_external=allow_external, allow_loopback=True
        )
        self._max_retries = max_retries
        self._max_input_chars = max_input_chars
        self._circuit = CircuitBreaker(failure_threshold=3, cooldown_seconds=30.0)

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
                    circuit_state=self._circuit.state,
                )
        except Exception as exc:
            return ModelHealthStatus(
                provider_name=self.provider_name,
                configured=True,
                available=False,
                mode="local",
                model_names=(),
                detail=f"Ollama daemon unreachable ({type(exc).__name__})",
                circuit_state=self._circuit.state,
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
        minimized = minimize_prompt_content(user_content, max_chars=self._max_input_chars)
        payload = {
            "model": model_name,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": minimized},
            ],
        }
        last_exc: Exception | None = None
        for _attempt in range(self._max_retries + 1):
            try:
                t0 = time.perf_counter()
                with httpx.Client(timeout=timeout_seconds) as client:
                    resp = client.post(f"{self._base_url}/api/chat", json=payload)
                    resp.raise_for_status()
                    data = resp.json()
                raw_msg = data.get("message", {}).get("content", "{}")
                validated = parse_structured_json_text(raw_msg)
                total_ns = int(data.get("total_duration") or 0)
                latency_ms = total_ns // 1_000_000 if total_ns > 0 else int((time.perf_counter() - t0) * 1000)
                in_tok = int(data.get("prompt_eval_count") or 0)
                out_tok = int(data.get("eval_count") or 0)
                self._circuit.record_success()
                return ModelInvocationResult(
                    provider_name=self.provider_name,
                    model_name=model_name,
                    model_version=str(data.get("model") or model_name),
                    parsed_json=validated,
                    latency_ms=latency_ms,
                    usage=ModelUsageMetrics(
                        prompt_tokens=in_tok,
                        completion_tokens=out_tok,
                        total_tokens=in_tok + out_tok,
                        estimated_cost_usd=0.0,
                    ),
                )
            except (PolicyViolationError, ValidationError):
                raise
            except Exception as exc:
                last_exc = exc
                if _attempt < self._max_retries:
                    time.sleep(min(2.0, 0.2 * (2 ** _attempt)))
        self._circuit.record_failure()
        raise ServiceUnavailableError(
            f"Ollama structured inference failed for task '{task}' ({type(last_exc).__name__})"
        )


class OpenAICompatibleModelProvider:
    """Explicit opt-in primary adapter for HTTPS OpenAI and OpenAI-compatible inference APIs."""

    provider_name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        allow_external: bool,
        max_retries: int = 2,
        max_input_chars: int = 60_000,
        circuit_failure_threshold: int = 3,
        circuit_cooldown_seconds: float = 60.0,
        input_cost_per_1m_usd: float = 0.15,
        output_cost_per_1m_usd: float = 0.60,
        default_model: str = "gpt-4o-mini",
        allow_loopback_for_test: bool = False,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not allow_external:
            raise PolicyViolationError(
                "External AI provider calls require explicit consent configuration"
            )
        if not api_key or not api_key.strip():
            raise PolicyViolationError("External AI API key is required")
        self._base_url = validate_provider_endpoint_url(
            base_url,
            allow_external=True,
            allow_loopback=allow_loopback_for_test,
        )
        self._api_key = api_key.strip()
        self._max_retries = max_retries
        self._max_input_chars = max_input_chars
        self._in_cost = input_cost_per_1m_usd
        self._out_cost = output_cost_per_1m_usd
        self._default_model = default_model
        self._sleep_fn = sleep_fn
        self._circuit = CircuitBreaker(
            failure_threshold=circuit_failure_threshold,
            cooldown_seconds=circuit_cooldown_seconds,
        )

    def _chat_completions_url(self) -> str:
        if self._base_url.endswith("/v1"):
            return f"{self._base_url}/chat/completions"
        return f"{self._base_url}/v1/chat/completions"

    def health_check(self) -> ModelHealthStatus:
        c_state = self._circuit.state
        return ModelHealthStatus(
            provider_name=self.provider_name,
            configured=True,
            available=(c_state != "open"),
            mode="external",
            model_names=(self._default_model,),
            detail=(
                "External OpenAI-compatible HTTPS provider configured (circuit open; cooling down)"
                if c_state == "open"
                else "External OpenAI-compatible HTTPS provider configured with explicit opt-in"
            ),
            circuit_state=c_state,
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
        minimized = minimize_prompt_content(user_content, max_chars=self._max_input_chars)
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
                {"role": "user", "content": minimized},
            ],
        }
        url = self._chat_completions_url()

        def _invoke() -> ModelInvocationResult:
            t0 = time.perf_counter()
            with httpx.Client(timeout=timeout_seconds) as client:
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
            latency_ms = int((time.perf_counter() - t0) * 1000)
            raw_msg = data["choices"][0]["message"]["content"]
            validated = parse_structured_json_text(raw_msg)
            usage_raw = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            in_tok = int(usage_raw.get("prompt_tokens") or 0)
            out_tok = int(usage_raw.get("completion_tokens") or 0)
            tot_tok = int(usage_raw.get("total_tokens") or (in_tok + out_tok))
            cost = estimate_token_cost_usd(
                prompt_tokens=in_tok,
                completion_tokens=out_tok,
                input_cost_per_1m=self._in_cost,
                output_cost_per_1m=self._out_cost,
            )
            return ModelInvocationResult(
                provider_name=self.provider_name,
                model_name=model_name,
                model_version=str(data.get("model") or model_name),
                parsed_json=validated,
                latency_ms=latency_ms,
                usage=ModelUsageMetrics(
                    prompt_tokens=in_tok,
                    completion_tokens=out_tok,
                    total_tokens=tot_tok,
                    estimated_cost_usd=cost,
                ),
            )

        return _execute_resilient_json_call(
            provider_name=self.provider_name,
            task=task,
            max_retries=self._max_retries,
            circuit_breaker=self._circuit,
            sleep_fn=self._sleep_fn,
            call_fn=_invoke,
        )


class AnthropicModelProvider:
    """Explicit opt-in primary adapter for HTTPS Anthropic Messages API."""

    provider_name = "anthropic"

    def __init__(
        self,
        *,
        base_url: str = "https://api.anthropic.com",
        api_key: str,
        allow_external: bool,
        max_retries: int = 2,
        max_input_chars: int = 60_000,
        circuit_failure_threshold: int = 3,
        circuit_cooldown_seconds: float = 60.0,
        input_cost_per_1m_usd: float = 3.0,
        output_cost_per_1m_usd: float = 15.0,
        default_model: str = "claude-3-5-sonnet-latest",
        allow_loopback_for_test: bool = False,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not allow_external:
            raise PolicyViolationError(
                "External AI provider calls require explicit consent configuration"
            )
        if not api_key or not api_key.strip():
            raise PolicyViolationError("Anthropic API key is required")
        self._base_url = validate_provider_endpoint_url(
            base_url,
            allow_external=True,
            allow_loopback=allow_loopback_for_test,
        )
        self._api_key = api_key.strip()
        self._max_retries = max_retries
        self._max_input_chars = max_input_chars
        self._in_cost = input_cost_per_1m_usd
        self._out_cost = output_cost_per_1m_usd
        self._default_model = default_model
        self._sleep_fn = sleep_fn
        self._circuit = CircuitBreaker(
            failure_threshold=circuit_failure_threshold,
            cooldown_seconds=circuit_cooldown_seconds,
        )

    def health_check(self) -> ModelHealthStatus:
        c_state = self._circuit.state
        return ModelHealthStatus(
            provider_name=self.provider_name,
            configured=True,
            available=(c_state != "open"),
            mode="external",
            model_names=(self._default_model,),
            detail=(
                "External Anthropic HTTPS provider configured (circuit open; cooling down)"
                if c_state == "open"
                else "External Anthropic HTTPS provider configured with explicit opt-in"
            ),
            circuit_state=c_state,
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
        minimized = minimize_prompt_content(user_content, max_chars=self._max_input_chars)
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model_name,
            "max_tokens": 2048,
            "temperature": 0,
            "system": f"{system_prompt}\nRespond strictly with a single valid JSON object and no commentary.",
            "messages": [{"role": "user", "content": minimized}],
        }
        url = f"{self._base_url}/v1/messages"

        def _invoke() -> ModelInvocationResult:
            t0 = time.perf_counter()
            with httpx.Client(timeout=timeout_seconds) as client:
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
            latency_ms = int((time.perf_counter() - t0) * 1000)
            blocks = data.get("content", [])
            text_parts = [
                str(b.get("text", ""))
                for b in blocks
                if isinstance(b, dict) and b.get("type") == "text"
            ]
            if not text_parts:
                raise ValueError("Anthropic response contained no text content block")
            validated = parse_structured_json_text("\n".join(text_parts))
            usage_raw = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            in_tok = int(usage_raw.get("input_tokens") or 0)
            out_tok = int(usage_raw.get("output_tokens") or 0)
            cost = estimate_token_cost_usd(
                prompt_tokens=in_tok,
                completion_tokens=out_tok,
                input_cost_per_1m=self._in_cost,
                output_cost_per_1m=self._out_cost,
            )
            return ModelInvocationResult(
                provider_name=self.provider_name,
                model_name=model_name,
                model_version=str(data.get("model") or model_name),
                parsed_json=validated,
                latency_ms=latency_ms,
                usage=ModelUsageMetrics(
                    prompt_tokens=in_tok,
                    completion_tokens=out_tok,
                    total_tokens=in_tok + out_tok,
                    estimated_cost_usd=cost,
                ),
            )

        return _execute_resilient_json_call(
            provider_name=self.provider_name,
            task=task,
            max_retries=self._max_retries,
            circuit_breaker=self._circuit,
            sleep_fn=self._sleep_fn,
            call_fn=_invoke,
        )


class ExplicitFallbackModelProvider:
    """Explicitly configured primary -> fallback orchestrator (never silently switches without consent)."""

    def __init__(
        self,
        *,
        primary: ModelProvider,
        fallback: ModelProvider,
        allow_external_fallback: bool,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._allow_external_fallback = allow_external_fallback

    @property
    def provider_name(self) -> str:
        return self._primary.provider_name

    def health_check(self) -> ModelHealthStatus:
        p = self._primary.health_check()
        f = self._fallback.health_check()
        return ModelHealthStatus(
            provider_name=p.provider_name,
            configured=p.configured,
            available=(p.available or f.available),
            mode=p.mode,
            model_names=p.model_names,
            detail=f"Primary: {p.detail}; Explicit fallback ({f.provider_name}): {f.detail}",
            circuit_state=p.circuit_state,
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
        try:
            return self._primary.generate_structured_json(
                task=task,
                model_name=model_name,
                system_prompt=system_prompt,
                user_content=user_content,
                timeout_seconds=timeout_seconds,
            )
        except ServiceUnavailableError as primary_exc:
            fb_health = self._fallback.health_check()
            if fb_health.mode == "external" and not self._allow_external_fallback:
                raise PolicyViolationError(
                    "Fallback to external AI provider is blocked without explicit external transmission authorization"
                ) from primary_exc
            logger.warning(
                "Primary AI provider '%s' unavailable (%s); invoking explicit fallback '%s'",
                self._primary.provider_name,
                type(primary_exc).__name__,
                self._fallback.provider_name,
            )
            return self._fallback.generate_structured_json(
                task=task,
                model_name=model_name,
                system_prompt=system_prompt,
                user_content=user_content,
                timeout_seconds=timeout_seconds,
            )


def _build_single_provider(provider_kind: str, settings: AppSettings) -> ModelProvider:
    if provider_kind == "ollama":
        return OllamaModelProvider(
            base_url=settings.ollama_base_url,
            allow_external=settings.ai_allow_external_provider,
            max_retries=settings.ai_max_retries,
            max_input_chars=settings.ai_max_input_chars,
        )
    if provider_kind == "openai_compatible":
        if not settings.external_ai_base_url or settings.external_ai_api_key is None:
            raise ServiceUnavailableError(
                "External AI provider URL and API key are required when ai_provider='openai_compatible'"
            )
        return OpenAICompatibleModelProvider(
            base_url=settings.external_ai_base_url,
            api_key=settings.external_ai_api_key.get_secret_value(),
            allow_external=settings.ai_allow_external_provider,
            max_retries=settings.ai_max_retries,
            max_input_chars=settings.ai_max_input_chars,
            circuit_failure_threshold=settings.ai_circuit_breaker_threshold,
            circuit_cooldown_seconds=settings.ai_circuit_breaker_cooldown_seconds,
            input_cost_per_1m_usd=settings.ai_cost_per_1m_input_tokens_usd,
            output_cost_per_1m_usd=settings.ai_cost_per_1m_output_tokens_usd,
            default_model=settings.ai_extraction_model,
        )
    if provider_kind == "anthropic":
        if settings.anthropic_api_key is None:
            raise ServiceUnavailableError(
                "Anthropic API key is required when ai_provider='anthropic'"
            )
        return AnthropicModelProvider(
            base_url=settings.anthropic_base_url,
            api_key=settings.anthropic_api_key.get_secret_value(),
            allow_external=settings.ai_allow_external_provider,
            max_retries=settings.ai_max_retries,
            max_input_chars=settings.ai_max_input_chars,
            circuit_failure_threshold=settings.ai_circuit_breaker_threshold,
            circuit_cooldown_seconds=settings.ai_circuit_breaker_cooldown_seconds,
            input_cost_per_1m_usd=settings.ai_cost_per_1m_input_tokens_usd,
            output_cost_per_1m_usd=settings.ai_cost_per_1m_output_tokens_usd,
            default_model=settings.ai_extraction_model,
        )
    return DisabledModelProvider()


def build_model_provider(settings: AppSettings) -> ModelProvider:
    """Build configured ModelProvider (and optional explicit fallback) from validated AppSettings."""
    primary = _build_single_provider(settings.ai_provider, settings)
    if (
        settings.ai_fallback_provider != "none"
        and settings.ai_fallback_provider != settings.ai_provider
    ):
        fallback = _build_single_provider(settings.ai_fallback_provider, settings)
        return ExplicitFallbackModelProvider(
            primary=primary,
            fallback=fallback,
            allow_external_fallback=settings.ai_allow_external_provider,
        )
    return primary


def invoke_tool_proposal_model(
    *,
    model_provider: ModelProvider,
    model_name: str,
    objective_fenced: str,
    context_fenced: str,
    tool_specs: list[dict[str, Any]],
    timeout_seconds: float,
) -> ModelInvocationResult:
    """Ask a configured ModelProvider to propose structured allowlisted tool calls (never executes tools)."""
    system_prompt = (
        "You are ClientVault's governed financial tool planner. "
        "You may ONLY propose calls to tools listed in the provided allowlist JSON schemas. "
        "Never propose raw SQL, shell commands, code execution, or unlisted tools. "
        "Return a JSON object strictly of the form: "
        '{"proposed_tools": [{"tool_name": "<name>", "tool_version": "<version>", "arguments": {...}, "rationale": "<why>"}]}.'
    )
    compact_specs = json.dumps(tool_specs, separators=(",", ":"))
    user_content = (
        f"Allowlisted Tool Contracts:\n{compact_specs}\n\n"
        f"Objective (fenced untrusted input):\n{objective_fenced}\n\n"
        f"Context (fenced untrusted input):\n{context_fenced}"
    )
    return model_provider.generate_structured_json(
        task="tool_proposal",
        model_name=model_name,
        system_prompt=system_prompt,
        user_content=user_content,
        timeout_seconds=timeout_seconds,
    )
