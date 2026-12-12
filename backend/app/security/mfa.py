"""TOTP authenticator (RFC 6238) and single-use recovery code services."""

from __future__ import annotations

import secrets
import time

import pyotp

from .tokens import SecretBox, hash_token

_RECOVERY_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


class TotpService:
    """Manages TOTP secret generation, AES-256-GCM storage, and replay-safe verification."""

    INTERVAL_SECONDS = 30
    VALID_WINDOW = 1

    def __init__(self, *, secret_box: SecretBox, issuer_name: str = "ClientVault") -> None:
        self._secret_box = secret_box
        self._issuer_name = issuer_name

    @staticmethod
    def generate_secret() -> str:
        """Generate a 160-bit Base32 TOTP shared secret."""
        return pyotp.random_base32(length=32)

    def encrypt_secret(self, secret: str, *, user_id: str) -> str:
        """Encrypt TOTP secret bound to user_id via AES-256-GCM."""
        return self._secret_box.encrypt(secret, associated_data=user_id)

    def decrypt_secret(self, encrypted_secret: str, *, user_id: str) -> str:
        """Decrypt TOTP secret bound to user_id."""
        return self._secret_box.decrypt(encrypted_secret, associated_data=user_id)

    def provisioning_uri(self, *, secret: str, account_email: str) -> str:
        """Build standard otpauth:// URI for authenticator app enrollment."""
        totp = pyotp.TOTP(secret, interval=self.INTERVAL_SECONDS, digits=6)
        return totp.provisioning_uri(name=account_email, issuer_name=self._issuer_name)

    def verify_code(
        self,
        *,
        secret: str,
        code: str,
        last_verified_step: int | None = None,
        now_timestamp: float | None = None,
    ) -> tuple[bool, int | None]:
        """Verify 6-digit TOTP code and reject replayed codes in the same/prior time step."""
        normalized = code.strip().replace(" ", "")
        if len(normalized) != 6 or not normalized.isdigit():
            return False, None

        ts = time.time() if now_timestamp is None else now_timestamp
        current_step = int(ts // self.INTERVAL_SECONDS)
        totp = pyotp.TOTP(secret, interval=self.INTERVAL_SECONDS, digits=6)

        for offset in range(-self.VALID_WINDOW, self.VALID_WINDOW + 1):
            candidate_step = current_step + offset
            if last_verified_step is not None and candidate_step <= last_verified_step:
                continue
            expected = totp.at(candidate_step * self.INTERVAL_SECONDS)
            if secrets.compare_digest(normalized, expected):
                return True, candidate_step

        return False, None


class RecoveryCodeService:
    """Generates and hashes single-use MFA recovery codes."""

    CODE_COUNT = 10

    @staticmethod
    def _random_group(length: int = 4) -> str:
        return "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(length))

    @classmethod
    def generate_codes(cls, count: int = CODE_COUNT) -> list[str]:
        """Generate high-entropy single-use recovery codes (returned to user once)."""
        return [
            f"{cls._random_group()}-{cls._random_group()}-{cls._random_group()}"
            for _ in range(count)
        ]

    @staticmethod
    def normalize_code(raw_code: str) -> str:
        """Normalize user-entered recovery code before SHA-256 hashing."""
        return raw_code.strip().upper().replace("-", "").replace(" ", "")

    @classmethod
    def hash_code(cls, raw_code: str) -> str:
        """Compute SHA-256 hash of a normalized recovery code."""
        return hash_token(f"recovery:{cls.normalize_code(raw_code)}")
