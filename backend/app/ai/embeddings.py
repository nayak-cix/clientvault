"""Storage-independent embedding provider abstraction with local deterministic, Ollama, and OpenAI-compatible adapters."""

from __future__ import annotations

import hashlib
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.core.config import AppSettings
from app.core.exceptions import PolicyViolationError, ServiceUnavailableError, ValidationError

from .models_adapter import CircuitBreaker, ModelUsageMetrics, minimize_prompt_content
from .security import validate_provider_endpoint_url

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*", re.IGNORECASE)


@dataclass(frozen=True)
class EmbeddingHealthStatus:
    """Sanitized availability snapshot for an embedding provider."""

    provider_name: str
    model_name: str
    dimensions: int
    available: bool
    mode: str  # local | external | deterministic
    detail: str
    circuit_state: str = "closed"


@dataclass(frozen=True)
class EmbeddingResult:
    """Dense embedding batch result decoupled from vector storage details."""

    provider_name: str
    model_name: str
    dimensions: int
    embeddings: list[list[float]]
    latency_ms: int
    usage: ModelUsageMetrics = field(default_factory=ModelUsageMetrics)


class EmbeddingProvider(Protocol):
    """Provider-independent text embedding interface."""

    provider_name: str
    model_name: str
    dimensions: int

    def health_check(self) -> EmbeddingHealthStatus: ...

    def embed_texts(
        self, texts: list[str], *, timeout_seconds: float = 30.0
    ) -> EmbeddingResult: ...


def l2_normalize(vector: list[float]) -> list[float]:
    """Return L2-normalized unit vector (or zero vector if norm is 0)."""
    norm = math.sqrt(sum(float(x) * float(x) for x in vector))
    if norm <= 0.0:
        return [0.0 for _ in vector]
    return [round(float(x) / norm, 8) for x in vector]


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute bounded cosine similarity in [-1.0, 1.0] safely."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for a, b in zip(vec_a, vec_b):
        fa = float(a)
        fb = float(b)
        dot += fa * fb
        na += fa * fa
        nb += fb * fb
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    val = dot / (math.sqrt(na) * math.sqrt(nb))
    return max(-1.0, min(1.0, val))


class DeterministicHashEmbeddingProvider:
    """Zero-dependency deterministic feature-hashing dense embedder for offline/local/test RAG."""

    provider_name = "deterministic_hash"

    def __init__(
        self, *, model_name: str = "hash-256-v1", dimensions: int = 256
    ) -> None:
        if dimensions < 32 or dimensions > 4096:
            raise ValidationError("embedding dimensions must be between 32 and 4096")
        self.model_name = model_name
        self.dimensions = dimensions

    def health_check(self) -> EmbeddingHealthStatus:
        return EmbeddingHealthStatus(
            provider_name=self.provider_name,
            model_name=self.model_name,
            dimensions=self.dimensions,
            available=True,
            mode="deterministic",
            detail="Deterministic local feature-hash embedder active",
        )

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        lowered = text.lower()
        tokens = _TOKEN_RE.findall(lowered)
        if not tokens:
            return vec

        # Word unigrams (weight 1.0), bigrams (weight 0.7), and char trigrams (weight 0.35)
        features: list[tuple[str, float]] = []
        for idx, tok in enumerate(tokens):
            features.append((f"w:{tok}", 1.0))
            if idx + 1 < len(tokens):
                features.append((f"b:{tok}_{tokens[idx + 1]}", 0.7))
            if len(tok) >= 3:
                for pos in range(len(tok) - 2):
                    features.append((f"c:{tok[pos : pos + 3]}", 0.35))

        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[bucket] += sign * weight
        return l2_normalize(vec)

    def embed_texts(
        self, texts: list[str], *, timeout_seconds: float = 30.0
    ) -> EmbeddingResult:
        del timeout_seconds
        start = time.perf_counter()
        vectors = [self._embed_one(t or "") for t in texts]
        elapsed = max(0, int((time.perf_counter() - start) * 1000))
        return EmbeddingResult(
            provider_name=self.provider_name,
            model_name=self.model_name,
            dimensions=self.dimensions,
            embeddings=vectors,
            latency_ms=elapsed,
        )


class OllamaEmbeddingProvider:
    """Local Ollama embedding adapter with SSRF validation and circuit breaker."""

    provider_name = "ollama"

    def __init__(
        self,
        *,
        base_url: str,
        model_name: str = "nomic-embed-text",
        dimensions: int = 768,
        circuit_breaker: CircuitBreaker | None = None,
    ) -> None:
        self._base_url = validate_provider_endpoint_url(
            base_url, allow_external=False, allow_loopback=True
        )
        self.model_name = model_name
        self.dimensions = dimensions
        self._breaker = circuit_breaker or CircuitBreaker()

    def health_check(self) -> EmbeddingHealthStatus:
        if not self._breaker.allow_request():
            return EmbeddingHealthStatus(
                provider_name=self.provider_name,
                model_name=self.model_name,
                dimensions=self.dimensions,
                available=False,
                mode="local",
                detail="Circuit breaker open",
                circuit_state=self._breaker.state,
            )
        try:
            with httpx.Client(timeout=3.0) as client:
                resp = client.get(f"{self._base_url}/api/tags")
                resp.raise_for_status()
            return EmbeddingHealthStatus(
                provider_name=self.provider_name,
                model_name=self.model_name,
                dimensions=self.dimensions,
                available=True,
                mode="local",
                detail="Ollama embedding endpoint reachable",
                circuit_state=self._breaker.state,
            )
        except Exception as exc:
            return EmbeddingHealthStatus(
                provider_name=self.provider_name,
                model_name=self.model_name,
                dimensions=self.dimensions,
                available=False,
                mode="local",
                detail=f"Ollama unavailable ({type(exc).__name__})",
                circuit_state=self._breaker.state,
            )

    def embed_texts(
        self, texts: list[str], *, timeout_seconds: float = 30.0
    ) -> EmbeddingResult:
        if not texts:
            return EmbeddingResult(
                provider_name=self.provider_name,
                model_name=self.model_name,
                dimensions=self.dimensions,
                embeddings=[],
                latency_ms=0,
            )
        if not self._breaker.allow_request():
            raise ServiceUnavailableError("Ollama embedding circuit breaker is open")
        start = time.perf_counter()
        try:
            with httpx.Client(timeout=timeout_seconds) as client:
                resp = client.post(
                    f"{self._base_url}/api/embed",
                    json={"model": self.model_name, "input": texts},
                )
                if resp.status_code == 404:
                    # Legacy Ollama endpoint (/api/embeddings) takes single prompt
                    vectors: list[list[float]] = []
                    for item in texts:
                        r2 = client.post(
                            f"{self._base_url}/api/embeddings",
                            json={"model": self.model_name, "prompt": item},
                        )
                        r2.raise_for_status()
                        vec = r2.json().get("embedding")
                        if not isinstance(vec, list) or not vec:
                            raise ServiceUnavailableError("Invalid Ollama embedding payload")
                        vectors.append(l2_normalize([float(x) for x in vec]))
                else:
                    resp.raise_for_status()
                    raw_vecs = resp.json().get("embeddings")
                    if not isinstance(raw_vecs, list) or len(raw_vecs) != len(texts):
                        raise ServiceUnavailableError("Invalid Ollama /api/embed response")
                    vectors = [l2_normalize([float(x) for x in v]) for v in raw_vecs]
            self._breaker.record_success()
            dim = len(vectors[0]) if vectors else self.dimensions
            self.dimensions = dim
            elapsed = max(0, int((time.perf_counter() - start) * 1000))
            return EmbeddingResult(
                provider_name=self.provider_name,
                model_name=self.model_name,
                dimensions=dim,
                embeddings=vectors,
                latency_ms=elapsed,
            )
        except ServiceUnavailableError:
            self._breaker.record_failure()
            raise
        except Exception as exc:
            self._breaker.record_failure()
            raise ServiceUnavailableError(
                f"Ollama embedding request failed ({type(exc).__name__})"
            ) from exc


class OpenAICompatibleEmbeddingProvider:
    """External OpenAI-compatible /v1/embeddings adapter enforcing consent and minimization."""

    provider_name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model_name: str = "text-embedding-3-small",
        dimensions: int = 1536,
        allow_external: bool = False,
        max_input_chars: int = 60_000,
        circuit_breaker: CircuitBreaker | None = None,
    ) -> None:
        if not allow_external:
            raise PolicyViolationError(
                "External embedding provider is disabled (ai_allow_external_provider=false)"
            )
        if not api_key or not api_key.strip():
            raise ValidationError("External embedding provider requires a valid API key")
        self._base_url = validate_provider_endpoint_url(
            base_url, allow_external=True, allow_loopback=False
        )
        self._api_key = api_key.strip()
        self.model_name = model_name
        self.dimensions = dimensions
        self._max_input_chars = max_input_chars
        self._breaker = circuit_breaker or CircuitBreaker()

    def health_check(self) -> EmbeddingHealthStatus:
        return EmbeddingHealthStatus(
            provider_name=self.provider_name,
            model_name=self.model_name,
            dimensions=self.dimensions,
            available=self._breaker.allow_request(),
            mode="external",
            detail="OpenAI-compatible embedding endpoint configured",
            circuit_state=self._breaker.state,
        )

    def embed_texts(
        self, texts: list[str], *, timeout_seconds: float = 30.0
    ) -> EmbeddingResult:
        if not texts:
            return EmbeddingResult(
                provider_name=self.provider_name,
                model_name=self.model_name,
                dimensions=self.dimensions,
                embeddings=[],
                latency_ms=0,
            )
        if not self._breaker.allow_request():
            raise ServiceUnavailableError("External embedding circuit breaker is open")

        minimized = [
            minimize_prompt_content(t or " ", max_chars=self._max_input_chars)
            for t in texts
        ]
        endpoint = (
            f"{self._base_url}/embeddings"
            if self._base_url.endswith("/v1")
            else f"{self._base_url}/v1/embeddings"
        )
        start = time.perf_counter()
        try:
            with httpx.Client(timeout=timeout_seconds) as client:
                resp = client.post(
                    endpoint,
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Content-Type": "application/json",
                    },
                    json={"model": self.model_name, "input": minimized},
                )
                if resp.status_code in (401, 403):
                    raise ServiceUnavailableError("External embedding authentication failed")
                if resp.status_code == 400:
                    raise ValidationError("External embedding rejected malformed input")
                resp.raise_for_status()
                body: dict[str, Any] = resp.json()
            data = sorted(body.get("data", []), key=lambda item: int(item.get("index", 0)))
            if len(data) != len(texts):
                raise ServiceUnavailableError("External embedding response count mismatch")
            vectors = [l2_normalize([float(x) for x in item["embedding"]]) for item in data]
            usage_raw = body.get("usage") or {}
            prompt_tokens = int(usage_raw.get("prompt_tokens", 0) or 0)
            total_tokens = int(usage_raw.get("total_tokens", prompt_tokens) or 0)
            self._breaker.record_success()
            dim = len(vectors[0]) if vectors else self.dimensions
            self.dimensions = dim
            elapsed = max(0, int((time.perf_counter() - start) * 1000))
            return EmbeddingResult(
                provider_name=self.provider_name,
                model_name=self.model_name,
                dimensions=dim,
                embeddings=vectors,
                latency_ms=elapsed,
                usage=ModelUsageMetrics(
                    prompt_tokens=prompt_tokens,
                    completion_tokens=0,
                    total_tokens=total_tokens,
                    estimated_cost_usd=0.0,
                ),
            )
        except (ValidationError, ServiceUnavailableError):
            self._breaker.record_failure()
            raise
        except Exception as exc:
            self._breaker.record_failure()
            raise ServiceUnavailableError(
                f"External embedding request failed ({type(exc).__name__})"
            ) from exc


def build_embedding_provider(settings: AppSettings) -> EmbeddingProvider:
    """Construct configured EmbeddingProvider independently of vector storage backend."""
    breaker = CircuitBreaker(
        failure_threshold=settings.ai_circuit_breaker_threshold,
        cooldown_seconds=settings.ai_circuit_breaker_cooldown_seconds,
    )
    if settings.embedding_provider == "ollama":
        return OllamaEmbeddingProvider(
            base_url=settings.ollama_base_url,
            model_name=settings.embedding_model,
            dimensions=settings.embedding_dimensions,
            circuit_breaker=breaker,
        )
    if settings.embedding_provider == "openai_compatible":
        return OpenAICompatibleEmbeddingProvider(
            base_url=settings.external_ai_base_url or "https://api.openai.com",
            api_key=(
                settings.external_ai_api_key.get_secret_value()
                if settings.external_ai_api_key is not None
                else None
            ),
            model_name=settings.embedding_model,
            dimensions=settings.embedding_dimensions,
            allow_external=settings.ai_allow_external_provider,
            max_input_chars=settings.ai_max_input_chars,
            circuit_breaker=breaker,
        )
    return DeterministicHashEmbeddingProvider(
        model_name=settings.embedding_model,
        dimensions=settings.embedding_dimensions,
    )
