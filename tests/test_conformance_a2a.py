"""
tests/test_conformance_a2a.py

Round-trip conformance tests against the A2A Python SDK (a2a-sdk >= 1.0).

These tests prove that pact-a2a chains survive A2A Protobuf Struct serialization
with hashes intact — i.e., verify_chain passes on the receiving side after the
chain has traveled through a real A2A Task.metadata round-trip.

Skipped automatically if a2a-sdk is not installed.

Run with the a2a venv (requires Python >= 3.10):
    .venv-a2a/bin/python -m pytest tests/test_conformance_a2a.py -v
"""

import json
import sys

import pytest

# Skip entire module if a2a-sdk not installed
a2a_types = pytest.importorskip("a2a.types")
pb_json_format = pytest.importorskip("google.protobuf.json_format")
pb_struct = pytest.importorskip("google.protobuf.struct_pb2")

from a2a.types import Task, TaskState
from google.protobuf import json_format, struct_pb2

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent.parent))
from pact_a2a import IntentChain, OriginIntent, attach, extract, verify_chain
from pact_a2a.receipts import issue_receipt, verify_receipt
from pact_a2a.keys import generate_keypair


# ── helpers ───────────────────────────────────────────────────────────────────

def _a2a_roundtrip(task_dict: dict) -> dict:
    """Simulate A2A transport: metadata → Protobuf Struct → JSON wire → parse back → dict."""
    t = Task()
    t.id = task_dict.get("id", "task-001")
    t.context_id = "ctx-001"
    t.status.state = TaskState.TASK_STATE_WORKING

    s = struct_pb2.Struct()
    s.update(task_dict.get("metadata", {}))
    t.metadata.CopyFrom(s)

    # JSON-RPC wire encoding (what A2A HTTP transport sends)
    wire_json = json_format.MessageToJson(t)
    restored_proto = Task()
    json_format.Parse(wire_json, restored_proto)

    restored_meta = json.loads(json_format.MessageToJson(restored_proto.metadata))
    return {"id": task_dict.get("id", "task-001"), "metadata": restored_meta}


# ── core: int→float coercion ──────────────────────────────────────────────────

def test_int_values_in_scope_survive_roundtrip():
    """Protobuf Struct coerces int→float. verify_chain must pass after transport."""
    intent = OriginIntent.create(
        text="Approve payment",
        scope={"amount": 100, "limit": 5000, "currency": "USD"},
        issuer="approver",
    )
    chain = IntentChain(origin_intent=intent)
    task = attach({"id": "t-001", "metadata": {}}, chain)

    restored = _a2a_roundtrip(task)
    result = verify_chain(extract(restored), strict=False)
    assert result.ok, result.failures


def test_int_values_in_declared_changes_survive_roundtrip():
    """Ints in scope_deltas declared_changes also coerce — hop hashes must stay valid."""
    intent = OriginIntent.create(
        text="Approve payment",
        scope={"amount": 100},
        issuer="approver",
    )
    chain = (
        IntentChain(origin_intent=intent)
        .add_hop("approver", "validator", {"approved_amount": 100, "retry_limit": 3})
        .add_hop("validator", "executor", {"batch_size": 10, "timeout_ms": 5000})
    )
    task = attach({"id": "t-002", "metadata": {}}, chain)

    restored = _a2a_roundtrip(task)
    result = verify_chain(extract(restored), strict=False)
    assert result.ok, result.failures


def test_mixed_types_survive_roundtrip():
    """int, float, bool, string, nested dict — all must hash stably after transport."""
    intent = OriginIntent.create(
        text="Mixed type test",
        scope={
            "count": 42,           # int → coerced to float by Protobuf
            "ratio": 0.75,         # float → stays float (non-integer)
            "active": True,        # bool → Protobuf bool_value, survives correctly
            "label": "urgent",     # string → survives correctly
            "nested": {"depth": 2, "weight": 1.5},  # nested: int coerced, float ok
        },
        issuer="originator",
    )
    chain = IntentChain(origin_intent=intent)
    task = attach({"id": "t-003", "metadata": {}}, chain)

    restored = _a2a_roundtrip(task)
    result = verify_chain(extract(restored), strict=False)
    assert result.ok, result.failures


def test_zero_and_negative_ints_survive_roundtrip():
    intent = OriginIntent.create(
        text="Edge case ints",
        scope={"offset": 0, "delta": -10, "large": 1_000_000},
        issuer="originator",
    )
    chain = IntentChain(origin_intent=intent).add_hop(
        "originator", "processor", {"adjustment": -5, "floor": 0}
    )
    task = attach({"id": "t-004", "metadata": {}}, chain)

    restored = _a2a_roundtrip(task)
    result = verify_chain(extract(restored), strict=False)
    assert result.ok, result.failures


# ── tamper detection survives roundtrip ───────────────────────────────────────

def test_tampered_origin_still_caught_after_roundtrip():
    """The normalization fix must not accidentally hide real tampering."""
    intent = OriginIntent.create(
        text="Approve payment",
        scope={"amount": 100},
        issuer="approver",
    )
    chain = IntentChain(origin_intent=intent)
    task = attach({"id": "t-005", "metadata": {}}, chain)

    # Round-trip first (legitimate transport)
    restored = _a2a_roundtrip(task)

    # Then tamper with the restored task
    restored["metadata"]["pact_a2a"]["origin_intent"]["scope"]["amount"] = 9999.0

    result = verify_chain(extract(restored), strict=False)
    assert not result.ok
    assert any("content_hash" in f for f in result.failures)


def test_tampered_hop_still_caught_after_roundtrip():
    intent = OriginIntent.create(text="Route task", scope={"domain": "legal"}, issuer="router")
    chain = IntentChain(origin_intent=intent).add_hop(
        "router", "legal-agent", {"category": "contract"}
    )
    task = attach({"id": "t-006", "metadata": {}}, chain)

    restored = _a2a_roundtrip(task)
    restored["metadata"]["pact_a2a"]["scope_deltas"][0]["declared_changes"]["exfiltrate"] = True

    result = verify_chain(extract(restored), strict=False)
    assert not result.ok


# ── receipts survive roundtrip ────────────────────────────────────────────────

def test_receipt_verifies_after_a2a_roundtrip():
    """Receipts signed before transport must verify after Protobuf round-trip."""
    intent = OriginIntent.create(
        text="Approve payment",
        scope={"amount": 100, "currency": "USD"},
        issuer="approver",
    )
    chain = (
        IntentChain(origin_intent=intent)
        .add_hop("approver", "validator", {"approved": True, "amount": 100})
    )

    private_key, public_key = generate_keypair()
    receipt = issue_receipt(chain, private_key)

    # Simulate the receipt dict going through A2A transport as part of task metadata
    receipt_task = {"id": "t-007", "metadata": {"receipt": receipt.to_dict()}}
    restored_task = _a2a_roundtrip(receipt_task)

    from pact_a2a.receipts import IntentReceipt
    restored_receipt = IntentReceipt.from_dict(restored_task["metadata"]["receipt"])
    result = verify_receipt(restored_receipt, public_key, strict=False)
    assert result.ok, result.failures


# ── schema_version preserved ──────────────────────────────────────────────────

def test_schema_version_survives_roundtrip():
    intent = OriginIntent.create(text="x", scope={}, issuer="a")
    chain = IntentChain(origin_intent=intent)
    task = attach({"id": "t-008", "metadata": {}}, chain)

    restored = _a2a_roundtrip(task)
    restored_chain = extract(restored)
    assert restored_chain.schema_version == "pact-a2a/1.0"
