"""
tests/test_receipts.py

Prove: receipts issue and verify cleanly, survive to_dict/from_dict roundtrip,
embed trust snapshots correctly, and catch every form of post-signing tampering.
"""

import pytest

from pact_a2a import FidelityError, IntentChain, OriginIntent
from pact_a2a.keys import (
    generate_keypair,
    key_fingerprint,
    private_key_from_hex,
    private_key_to_hex,
    public_key_from_hex,
    public_key_to_hex,
)
from pact_a2a.receipts import IntentReceipt, TrustSnapshot, issue_receipt, verify_receipt


# ── fixtures ──────────────────────────────────────────────────────────────────

def _chain():
    intent = OriginIntent.create(
        text="Approve payment",
        scope={"amount": 100, "currency": "USD"},
        issuer="approver",
    )
    return (
        IntentChain(origin_intent=intent)
        .add_hop("approver",   "validator", {"validated": True})
        .add_hop("validator",  "executor",  {"payment_method": "card"})
    )


class MockTrustClient:
    """Stand-in for pact_ax_client.TrustClient — no server required in tests."""

    def __init__(self, scores: dict):
        self._scores = scores

    def get(self, from_agent, to_agent):
        class _R:
            pass
        r = _R()
        r.score = self._scores.get((from_agent, to_agent), 0.5)
        return r


# ── happy path ────────────────────────────────────────────────────────────────

def test_receipt_issues_and_verifies():
    private_key, public_key = generate_keypair()
    receipt = issue_receipt(_chain(), private_key, issuer_key_id=key_fingerprint(public_key))
    result = verify_receipt(receipt, public_key, strict=False)
    assert result.ok, result.failures


def test_strict_verify_does_not_raise_on_valid_receipt():
    private_key, public_key = generate_keypair()
    verify_receipt(issue_receipt(_chain(), private_key), public_key)  # raises if not ok


def test_receipt_roundtrip_via_dict():
    private_key, public_key = generate_keypair()
    receipt = issue_receipt(_chain(), private_key, issuer_key_id="test-key")
    restored = IntentReceipt.from_dict(receipt.to_dict())
    result = verify_receipt(restored, public_key, strict=False)
    assert result.ok, result.failures


def test_receipt_fields_populated():
    private_key, public_key = generate_keypair()
    fingerprint = key_fingerprint(public_key)
    receipt = issue_receipt(_chain(), private_key, issuer_key_id=fingerprint)
    assert receipt.issuer_key_id == fingerprint
    assert receipt.issued_at
    assert receipt.signature
    assert receipt.schema_version == "pact-a2a-receipt/1.0"


# ── trust snapshot ────────────────────────────────────────────────────────────

def test_receipt_with_trust_snapshot():
    private_key, public_key = generate_keypair()
    trust_client = MockTrustClient({
        ("approver",  "validator"): 0.85,
        ("validator", "executor"):  0.72,
    })
    receipt = issue_receipt(_chain(), private_key, trust_client=trust_client)

    assert len(receipt.trust_snapshot) == 2
    assert receipt.trust_snapshot[0].hop == 1
    assert receipt.trust_snapshot[0].agent_id == "validator"
    assert receipt.trust_snapshot[0].score == 0.85
    assert receipt.trust_snapshot[1].hop == 2
    assert receipt.trust_snapshot[1].agent_id == "executor"
    assert receipt.trust_snapshot[1].score == 0.72

    result = verify_receipt(receipt, public_key, strict=False)
    assert result.ok, result.failures


def test_receipt_without_trust_client_has_empty_snapshot():
    private_key, public_key = generate_keypair()
    receipt = issue_receipt(_chain(), private_key)
    assert receipt.trust_snapshot == []
    result = verify_receipt(receipt, public_key, strict=False)
    assert result.ok, result.failures


def test_trust_snapshot_fallback_on_unavailable_score():
    """An unavailable PACT-AX score falls back to 0.5 neutral — doesn't fail issuance."""
    class FailingTrustClient:
        def get(self, *_):
            raise RuntimeError("PACT-AX unreachable")

    private_key, public_key = generate_keypair()
    receipt = issue_receipt(_chain(), private_key, trust_client=FailingTrustClient())
    assert all(s.score == 0.5 for s in receipt.trust_snapshot)
    result = verify_receipt(receipt, public_key, strict=False)
    assert result.ok, result.failures


# ── tampering caught ──────────────────────────────────────────────────────────

def test_tampered_chain_origin_fails_both_checks():
    """Rewriting origin text breaks the chain hash AND the signature."""
    private_key, public_key = generate_keypair()
    receipt = issue_receipt(_chain(), private_key)
    d = receipt.to_dict()
    d["chain"]["origin_intent"]["text"] = "Approve payment of $9999999"
    tampered = IntentReceipt.from_dict(d)
    result = verify_receipt(tampered, public_key, strict=False)
    assert not result.ok
    assert any("content_hash" in f for f in result.failures)
    assert any("signature" in f for f in result.failures)


def test_tampered_trust_snapshot_breaks_signature():
    """Inflating a trust score after signing breaks the signature — score is part of the payload."""
    private_key, public_key = generate_keypair()
    trust_client = MockTrustClient({("approver", "validator"): 0.9, ("validator", "executor"): 0.8})
    receipt = issue_receipt(_chain(), private_key, trust_client=trust_client)
    d = receipt.to_dict()
    d["trust_snapshot"][0]["score"] = 0.05  # silently deflated after signing
    tampered = IntentReceipt.from_dict(d)
    result = verify_receipt(tampered, public_key, strict=False)
    assert not result.ok
    assert any("signature" in f for f in result.failures)


def test_wrong_public_key_fails_signature():
    private_key, _ = generate_keypair()
    _, other_public_key = generate_keypair()
    receipt = issue_receipt(_chain(), private_key)
    result = verify_receipt(receipt, other_public_key, strict=False)
    assert not result.ok
    assert any("signature" in f for f in result.failures)


def test_strict_verify_raises_fidelity_error_on_wrong_key():
    private_key, _ = generate_keypair()
    _, wrong_key = generate_keypair()
    receipt = issue_receipt(_chain(), private_key)
    with pytest.raises(FidelityError, match="signature"):
        verify_receipt(receipt, wrong_key)


# ── key helpers ───────────────────────────────────────────────────────────────

def test_key_hex_roundtrip():
    """Keys survive hex serialization — restored keys sign and verify correctly."""
    private_key, public_key = generate_keypair()
    restored_priv = private_key_from_hex(private_key_to_hex(private_key))
    restored_pub  = public_key_from_hex(public_key_to_hex(public_key))
    receipt = issue_receipt(_chain(), restored_priv)
    result = verify_receipt(receipt, restored_pub, strict=False)
    assert result.ok, result.failures


def test_key_fingerprint_is_deterministic():
    _, public_key = generate_keypair()
    assert key_fingerprint(public_key) == key_fingerprint(public_key)


def test_different_keys_have_different_fingerprints():
    _, pub1 = generate_keypair()
    _, pub2 = generate_keypair()
    assert key_fingerprint(pub1) != key_fingerprint(pub2)
