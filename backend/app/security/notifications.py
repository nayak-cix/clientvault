"""Email notification provider abstraction for verification, invitations, and password resets."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Protocol

logger = logging.getLogger("clientvault.notifications")


@dataclass(frozen=True)
class EmailDispatchRecord:
    """Outbox payload passed to an EmailNotificationProvider (never logged in plaintext)."""

    recipient_email: str
    template_name: str
    subject: str
    action_token: str
    metadata: dict[str, str] = field(default_factory=dict)


class EmailNotificationProvider(Protocol):
    """Abstraction decoupling IAM workflows from concrete SMTP/SES providers."""

    def send(self, message: EmailDispatchRecord) -> None: ...


class LoggingNullEmailProvider:
    """Default local provider that records delivery metadata without logging raw tokens."""

    def send(self, message: EmailDispatchRecord) -> None:
        logger.info(
            "Email notification queued via null provider (template=%s)",
            message.template_name,
        )


class InMemoryEmailProvider:
    """Test-only outbox capturing dispatched verification/reset/invitation tokens."""

    def __init__(self) -> None:
        self.sent: list[EmailDispatchRecord] = []

    def send(self, message: EmailDispatchRecord) -> None:
        self.sent.append(message)

    def clear(self) -> None:
        self.sent.clear()
