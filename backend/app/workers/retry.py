"""Bounded exponential backoff retry policy for background jobs."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RetryPolicy:
    """Calculates capped exponential retry delays and dead-letter exhaustion."""

    max_attempts: int = 3
    base_backoff_seconds: float = 2.0
    max_backoff_seconds: float = 60.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.base_backoff_seconds <= 0:
            raise ValueError("base_backoff_seconds must be > 0")
        if self.max_backoff_seconds < self.base_backoff_seconds:
            raise ValueError("max_backoff_seconds must be >= base_backoff_seconds")

    def delay_for_attempt(self, attempt_number: int) -> float:
        """Return bounded exponential delay in seconds for 1-based attempt_number."""
        if attempt_number < 1:
            raise ValueError("attempt_number must be >= 1")
        raw = self.base_backoff_seconds * (2 ** (attempt_number - 1))
        return float(min(self.max_backoff_seconds, raw))

    def should_retry(self, attempt_count: int) -> bool:
        """Return True if another attempt remains below max_attempts."""
        return attempt_count < self.max_attempts
