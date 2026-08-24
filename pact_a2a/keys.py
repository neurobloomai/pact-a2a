"""
pact_a2a/keys.py

Ed25519 key helpers for pact-a2a receipt signing.

Requires: pip install "pact-a2a[receipts]"

generate_keypair()          — new Ed25519 (private_key, public_key)
private_key_to/from_hex()   — serialize/load 32-byte raw private key
public_key_to/from_hex()    — serialize/load 32-byte raw public key
key_fingerprint(public_key) — SHA-256 of raw public key bytes (use as issuer_key_id)
"""

from __future__ import annotations

import hashlib

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)


def generate_keypair() -> tuple:
    """Generate a new Ed25519 keypair. Returns (private_key, public_key)."""
    private_key = Ed25519PrivateKey.generate()
    return private_key, private_key.public_key()


def private_key_to_hex(private_key: Ed25519PrivateKey) -> str:
    """Serialize private key to hex-encoded raw bytes (32 bytes → 64 hex chars)."""
    raw = private_key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    return raw.hex()


def private_key_from_hex(hex_str: str) -> Ed25519PrivateKey:
    """Load Ed25519 private key from hex-encoded raw bytes."""
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(hex_str))


def public_key_to_hex(public_key: Ed25519PublicKey) -> str:
    """Serialize public key to hex-encoded raw bytes (32 bytes → 64 hex chars)."""
    raw = public_key.public_bytes(Encoding.Raw, PublicFormat.Raw)
    return raw.hex()


def public_key_from_hex(hex_str: str) -> Ed25519PublicKey:
    """Load Ed25519 public key from hex-encoded raw bytes."""
    return Ed25519PublicKey.from_public_bytes(bytes.fromhex(hex_str))


def key_fingerprint(public_key: Ed25519PublicKey) -> str:
    """SHA-256 fingerprint of raw public key bytes (64 hex chars).

    Use as issuer_key_id when calling issue_receipt — lets auditors identify
    which public key to verify against without embedding the full key in the receipt.
    """
    raw = public_key.public_bytes(Encoding.Raw, PublicFormat.Raw)
    return hashlib.sha256(raw).hexdigest()
