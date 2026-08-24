"""
pact_a2a/receipts.py

IntentReceipt — signed, auditor-portable attestation of a full IntentChain.

Requires: pip install "pact-a2a[receipts]"

issue_receipt(chain, private_key)   — signs chain + trust snapshot with Ed25519
verify_receipt(receipt, public_key) — verifies signature and chain integrity
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from .primitives import IntentChain, _normalize_numbers
from .verify import FidelityError, VerificationResult, verify_chain

RECEIPT_SCHEMA_VERSION = "pact-a2a-receipt/1.0"


@dataclass
class TrustSnapshot:
    """Trust score for a single hop agent, captured at receipt-generation time."""

    hop: int
    agent_id: str
    score: float
    snapshotted_at: str  # ISO 8601

    def to_dict(self) -> Dict[str, Any]:
        return {
            "hop": self.hop,
            "agent_id": self.agent_id,
            "score": self.score,
            "snapshotted_at": self.snapshotted_at,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "TrustSnapshot":
        try:
            return cls(
                hop=d["hop"],
                agent_id=d["agent_id"],
                score=d["score"],
                snapshotted_at=d["snapshotted_at"],
            )
        except KeyError as exc:
            raise ValueError(f"TrustSnapshot.from_dict: missing required field {exc}") from exc


@dataclass
class IntentReceipt:
    """
    Signed attestation of a full IntentChain.

    Contains the chain, an optional per-hop trust snapshot, and an Ed25519
    signature over the canonical payload. An auditor needs only the issuer's
    public key to verify the entire record — no access to the original task,
    the PACT-AX server, or any private key.

    Serialize with to_dict() / from_dict() for storage or transport.
    """

    chain: IntentChain
    trust_snapshot: List[TrustSnapshot]
    issued_at: str
    issuer_key_id: str      # fingerprint of the signing key; use keys.key_fingerprint()
    signature: str          # hex-encoded Ed25519 signature
    schema_version: str = RECEIPT_SCHEMA_VERSION

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "chain": self.chain.to_dict(),
            "trust_snapshot": [t.to_dict() for t in self.trust_snapshot],
            "issued_at": self.issued_at,
            "issuer_key_id": self.issuer_key_id,
            "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "IntentReceipt":
        try:
            return cls(
                schema_version=d.get("schema_version", RECEIPT_SCHEMA_VERSION),
                chain=IntentChain.from_dict(d["chain"]),
                trust_snapshot=[
                    TrustSnapshot.from_dict(t) for t in d.get("trust_snapshot", [])
                ],
                issued_at=d["issued_at"],
                issuer_key_id=d["issuer_key_id"],
                signature=d["signature"],
            )
        except KeyError as exc:
            raise ValueError(
                f"IntentReceipt.from_dict: missing required field {exc}"
            ) from exc


def _payload_bytes(
    chain: IntentChain,
    trust_snapshot: List[TrustSnapshot],
    issued_at: str,
) -> bytes:
    """Canonical payload bytes — deterministic; what Ed25519 signs and verifies over."""
    payload = {
        "chain": chain.to_dict(),
        "trust_snapshot": [t.to_dict() for t in trust_snapshot],
        "issued_at": issued_at,
    }
    return json.dumps(
        _normalize_numbers(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode()


def issue_receipt(
    chain: IntentChain,
    private_key: Ed25519PrivateKey,
    *,
    issuer_key_id: str = "",
    trust_client: Optional[Any] = None,
) -> IntentReceipt:
    """
    Sign an IntentChain and produce an auditor-portable IntentReceipt.

    Parameters
    ----------
    chain : IntentChain
        The chain to attest. verify_chain is NOT called here — callers should
        verify the chain before issuing a receipt, but issue_receipt makes no
        assumption about prior verification.
    private_key : Ed25519PrivateKey
        The issuer's signing key.
    issuer_key_id : str
        Identifies which public key corresponds to this signature.
        Use keys.key_fingerprint(private_key.public_key()) for a canonical value.
    trust_client : optional pact_ax_client.TrustClient
        If provided, queries PACT-AX for the trust score of each hop's to_agent
        at receipt-generation time and embeds a TrustSnapshot per hop.
        Unavailable scores fall back to 0.5 (neutral) rather than failing.

    Returns
    -------
    IntentReceipt
    """
    issued_at = datetime.now(timezone.utc).isoformat()

    trust_snapshot: List[TrustSnapshot] = []
    if trust_client is not None:
        for delta in chain.scope_deltas:
            try:
                score = trust_client.get(delta.from_agent, delta.to_agent).score
            except Exception:
                score = 0.5
            trust_snapshot.append(TrustSnapshot(
                hop=delta.hop,
                agent_id=delta.to_agent,
                score=score,
                snapshotted_at=issued_at,
            ))

    payload = _payload_bytes(chain, trust_snapshot, issued_at)
    signature = private_key.sign(payload).hex()

    return IntentReceipt(
        chain=chain,
        trust_snapshot=trust_snapshot,
        issued_at=issued_at,
        issuer_key_id=issuer_key_id,
        signature=signature,
    )


def verify_receipt(
    receipt: IntentReceipt,
    public_key: Ed25519PublicKey,
    *,
    strict: bool = True,
) -> VerificationResult:
    """
    Verify an IntentReceipt.

    Two independent checks, both must pass:
      1. Chain integrity — verify_chain on the embedded chain (hash checks only)
      2. Ed25519 signature — over canonical(chain + trust_snapshot + issued_at)

    Parameters
    ----------
    receipt : IntentReceipt
    public_key : Ed25519PublicKey
        The issuer's public key. Auditors only need this — no private key required.
    strict : bool, default True
        Raise FidelityError on failure. Pass strict=False to inspect .failures.

    Returns
    -------
    VerificationResult — .ok, .failures, .reason
    """
    failures: List[str] = []

    # 1. Chain integrity
    chain_result = verify_chain(receipt.chain, strict=False)
    if not chain_result.ok:
        failures.extend(chain_result.failures)

    # 2. Ed25519 signature
    try:
        payload = _payload_bytes(receipt.chain, receipt.trust_snapshot, receipt.issued_at)
        public_key.verify(bytes.fromhex(receipt.signature), payload)
    except InvalidSignature:
        failures.append(
            "receipt signature invalid — chain or trust snapshot was altered after signing, "
            "or wrong public key"
        )
    except Exception as exc:
        failures.append(f"receipt signature check failed: {exc}")

    ok = len(failures) == 0
    result = VerificationResult(ok=ok, failures=failures)
    if strict and not ok:
        raise FidelityError("; ".join(failures))
    return result
