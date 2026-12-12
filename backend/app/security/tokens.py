"""Cryptographic token generation, SHA-256 hashing, IP hashing, and AES-256-GCM SecretBox."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.exceptions import ConfigurationError, PolicyViolationError

_DEV_FALLBACK_KEY_MATERIAL = b"clientvault-local-dev-only-mfa-key-material-not-for-prod"


def generate_opaque_token(nbytes: int = 32) -> str:
    """Generate a high-entropy URL-safe opaque token (default 256 bits)."""
    if nbytes < 16:
        raise ValueError("Token entropy must be at least 16 bytes")
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    """Compute lowercase SHA-256 hex digest of an opaque token or recovery code."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def constant_time_equals(left: str, right: str) -> bool:
    """Compare two strings in constant time."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def hash_ip(ip_address: str | None, *, salt: str) -> str | None:
    """Produce a privacy-minimized HMAC-SHA256 digest of a client IP address."""
    if not ip_address:
        return None
    cleaned = ip_address.strip()
    if not cleaned:
        return None
    return hmac.new(
        salt.encode("utf-8"),
        cleaned.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


class SecretBox:
    """AEAD (AES-256-GCM) encryption for protecting TOTP shared secrets at rest."""

    VERSION = "v1"

    def __init__(
        self,
        *,
        key_material: str | None,
        key_id: str,
        env: str,
    ) -> None:
        if env in ("staging", "production") and not key_material:
            raise ConfigurationError(
                "MFA encryption key material is required in staging/production"
            )
        raw_ikm = (
            key_material.encode("utf-8")
            if key_material
            else _DEV_FALLBACK_KEY_MATERIAL
        )
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=b"clientvault-secretbox-v1",
            info=f"mfa:{key_id}".encode("utf-8"),
        )
        self._key = hkdf.derive(raw_ikm)
        self._aead = AESGCM(self._key)
        self.key_id = key_id

    def encrypt(self, plaintext: str, *, associated_data: str) -> str:
        """Encrypt plaintext with a random 96-bit nonce and authenticated AAD."""
        nonce = os.urandom(12)
        aad = f"{self.key_id}:{associated_data}".encode("utf-8")
        ct = self._aead.encrypt(nonce, plaintext.encode("utf-8"), aad)
        nonce_b64 = base64.urlsafe_b64encode(nonce).decode("ascii")
        ct_b64 = base64.urlsafe_b64encode(ct).decode("ascii")
        return f"{self.VERSION}:{self.key_id}:{nonce_b64}:{ct_b64}"

    def decrypt(self, token: str, *, associated_data: str) -> str:
        """Decrypt and authenticate ciphertext bound to associated_data."""
        parts = token.split(":", 3)
        if len(parts) != 4 or parts[0] != self.VERSION:
            raise PolicyViolationError("Malformed encrypted MFA secret envelope")
        _, stored_key_id, nonce_b64, ct_b64 = parts
        if stored_key_id != self.key_id:
            raise PolicyViolationError("Encrypted secret key_id mismatch")
        try:
            nonce = base64.urlsafe_b64decode(nonce_b64.encode("ascii"))
            ct = base64.urlsafe_b64decode(ct_b64.encode("ascii"))
            aad = f"{stored_key_id}:{associated_data}".encode("utf-8")
            pt = self._aead.decrypt(nonce, ct, aad)
            return pt.decode("utf-8")
        except (InvalidTag, ValueError) as exc:
            raise PolicyViolationError("Failed to authenticate encrypted MFA secret") from exc
