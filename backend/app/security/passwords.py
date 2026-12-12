"""Argon2id password hashing, verification, and usability-focused policy checks."""

from __future__ import annotations

import hashlib
from typing import Protocol

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.core.exceptions import ValidationError


class CompromisedPasswordChecker(Protocol):
    """Privacy-preserving compromised-password screening abstraction."""

    def is_compromised(self, password: str) -> bool: ...


class StaticCompromisedPasswordChecker:
    """Offline SHA-256 hash-prefix checker against well-known breached passphrases."""

    def __init__(self, blocked_sha256_hashes: set[str] | None = None) -> None:
        self._blocked = blocked_sha256_hashes or {
            hashlib.sha256(b"password123456").hexdigest(),
            hashlib.sha256(b"123456789012").hexdigest(),
            hashlib.sha256(b"correcthorsebatterystaple").hexdigest(),
            hashlib.sha256(b"clientvault123").hexdigest(),
        }

    def is_compromised(self, password: str) -> bool:
        digest = hashlib.sha256(password.encode("utf-8")).hexdigest()
        return digest in self._blocked


class PasswordHasherService:
    """Vetted Argon2id hashing and verification service."""

    MIN_LENGTH = 12
    MAX_LENGTH = 128

    def __init__(
        self,
        *,
        time_cost: int = 3,
        memory_cost_kib: int = 65536,
        parallelism: int = 4,
        compromised_checker: CompromisedPasswordChecker | None = None,
        check_compromised: bool = False,
    ) -> None:
        self._hasher = PasswordHasher(
            time_cost=time_cost,
            memory_cost=memory_cost_kib,
            parallelism=parallelism,
            hash_len=32,
            salt_len=16,
            type=Type.ID,
        )
        self._compromised_checker = (
            compromised_checker or StaticCompromisedPasswordChecker()
        )
        self._check_compromised = check_compromised
        # Precomputed dummy Argon2id hash for uniform timing on unknown email login
        self._dummy_hash = self._hasher.hash("ClientVault-Timing-Shield-Dummy-Value-01")

    def validate_policy(self, password: str) -> None:
        """Enforce length and compromised-password rules without arbitrary complexity rules."""
        if len(password) < self.MIN_LENGTH:
            raise ValidationError(
                f"Password must be at least {self.MIN_LENGTH} characters long"
            )
        if len(password) > self.MAX_LENGTH:
            raise ValidationError(
                f"Password must not exceed {self.MAX_LENGTH} characters"
            )
        if not password.strip():
            raise ValidationError("Password cannot consist solely of whitespace")
        if self._check_compromised and self._compromised_checker.is_compromised(password):
            raise ValidationError(
                "Choose a stronger passphrase not found in compromised password lists"
            )

    def hash_password(self, password: str) -> str:
        """Validate policy and hash password using Argon2id with unique random salt."""
        self.validate_policy(password)
        return self._hasher.hash(password)

    def verify_password(self, password: str, password_hash: str) -> bool:
        """Verify candidate password in constant time via Argon2id."""
        try:
            return bool(self._hasher.verify(password_hash, password))
        except (VerifyMismatchError, InvalidHashError):
            return False

    def verify_dummy(self, password: str) -> None:
        """Burn equivalent Argon2id verification work when user account is missing."""
        try:
            self._hasher.verify(self._dummy_hash, password)
        except (VerifyMismatchError, InvalidHashError):
            return None

    def needs_rehash(self, password_hash: str) -> bool:
        """Return True if stored Argon2id parameters are weaker than current policy."""
        try:
            return bool(self._hasher.check_needs_rehash(password_hash))
        except InvalidHashError:
            return True
