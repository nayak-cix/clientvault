"""Thread-safe in-process observability counters without external infrastructure."""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock
from typing import Any


@dataclass
class ObservabilityRegistry:
    """Tracks sanitized operational counters for health, diagnostics, and LLM usage."""

    _lock: Lock = field(default_factory=Lock, repr=False)
    health_checks_total: int = 0
    readiness_failures_total: int = 0
    ai_requests_total: int = 0
    ai_failures_total: int = 0
    ai_prompt_tokens_total: int = 0
    ai_completion_tokens_total: int = 0
    ai_estimated_cost_usd: float = 0.0
    _trace_recorder: Any | None = field(default=None, repr=False)

    def set_trace_recorder(self, recorder: Any | None) -> None:
        with self._lock:
            self._trace_recorder = recorder

    def record_trace(self, **kwargs: Any) -> Any:
        recorder = self._trace_recorder
        if recorder is None:
            return None
        return recorder.record_trace(**kwargs)

    def record_health_check(self, *, ready: bool) -> None:
        with self._lock:
            self.health_checks_total += 1
            if not ready:
                self.readiness_failures_total += 1

    def record_ai_usage(
        self,
        *,
        prompt_tokens: int,
        completion_tokens: int,
        estimated_cost_usd: float,
        success: bool = True,
    ) -> None:
        with self._lock:
            self.ai_requests_total += 1
            if not success:
                self.ai_failures_total += 1
            self.ai_prompt_tokens_total += max(0, prompt_tokens)
            self.ai_completion_tokens_total += max(0, completion_tokens)
            self.ai_estimated_cost_usd = round(
                self.ai_estimated_cost_usd + max(0.0, estimated_cost_usd), 8
            )

    def snapshot(self) -> dict[str, int | float]:
        with self._lock:
            return {
                "health_checks_total": self.health_checks_total,
                "readiness_failures_total": self.readiness_failures_total,
                "ai_requests_total": self.ai_requests_total,
                "ai_failures_total": self.ai_failures_total,
                "ai_prompt_tokens_total": self.ai_prompt_tokens_total,
                "ai_completion_tokens_total": self.ai_completion_tokens_total,
                "ai_estimated_cost_usd": self.ai_estimated_cost_usd,
            }
