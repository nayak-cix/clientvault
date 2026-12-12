"""Thread-safe in-process observability counters without external infrastructure."""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock


@dataclass
class ObservabilityRegistry:
    """Tracks sanitized operational counters for health and diagnostics."""

    _lock: Lock = field(default_factory=Lock, repr=False)
    health_checks_total: int = 0
    readiness_failures_total: int = 0

    def record_health_check(self, *, ready: bool) -> None:
        with self._lock:
            self.health_checks_total += 1
            if not ready:
                self.readiness_failures_total += 1

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return {
                "health_checks_total": self.health_checks_total,
                "readiness_failures_total": self.readiness_failures_total,
            }
