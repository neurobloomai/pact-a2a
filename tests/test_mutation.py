"""
tests/test_mutation.py

Prove: a hop that mutates scope without a declared scope_delta fails
verification even when Agent Card signatures are valid.

"Agent Card signatures are valid" is simulated by the fact that all
trust/routing checks (pact-ax-client side) are bypassed here — we only
call verify_chain, which is the fidelity layer. The test demonstrates that
fidelity failure is independent of and not rescued by authorization success.
"""

import pytest
from pact_a2a import FidelityError, IntentChain, OriginIntent, attach, extract, verify_chain


# ── undeclared scope expansion (the core guarantee) ──────────────────────────

def test_undeclared_scope_addition_fails():
    """
    Agent receives task, acts on an expanded scope not recorded in any delta.
    Agent Card signatures are valid — trust check passes.
    Fidelity check must still fail.
    """
    intent = OriginIntent.create(
        text="Summarize document",
        scope={"document": "q3.pdf", "max_length": 500},
        issuer="orchestrator",
    )
    chain = IntentChain(origin_intent=intent).add_hop(
        from_agent="orchestrator",
        to_agent="summarizer",
        declared_changes={"max_length": 500},
    )

    # Summarizer quietly expanded scope — not in any delta
    undeclared = dict(chain.effective_scope())
    undeclared["also_email_results"] = True  # ← not declared

    result = verify_chain(chain, claimed_scope=undeclared, strict=False)

    assert not result.ok
    assert "undeclared" in result.reason


def test_undeclared_scope_value_change_fails():
    """Changing a scope value without declaring it also fails."""
    intent = OriginIntent.create(
        text="Approve payment",
        scope={"amount": 100, "currency": "USD"},
        issuer="approver",
    )
    chain = IntentChain(origin_intent=intent)

    # Executor inflates the amount without any declared delta
    claimed = {"amount": 9999, "currency": "USD"}

    result = verify_chain(chain, claimed_scope=claimed, strict=False)
    assert not result.ok
    assert "undeclared" in result.reason


# ── tampered origin_intent ────────────────────────────────────────────────────

def test_tampered_origin_text_fails():
    """Rewriting origin_intent.text while keeping the old hash fails."""
    intent = OriginIntent.create(
        text="Read document", scope={"doc": "safe.pdf"}, issuer="reader"
    )
    chain = IntentChain(origin_intent=intent)

    d = chain.to_dict()
    d["origin_intent"]["text"] = "Delete all documents"  # ← tampered

    tampered = IntentChain.from_dict(d)
    result = verify_chain(tampered, strict=False)

    assert not result.ok
    assert "content_hash" in result.reason


def test_tampered_origin_scope_fails():
    """Widening origin scope while keeping old hash fails."""
    intent = OriginIntent.create(
        text="Transfer funds",
        scope={"amount": 100, "recipient": "alice"},
        issuer="bank-agent",
    )
    chain = IntentChain(origin_intent=intent)

    d = chain.to_dict()
    d["origin_intent"]["scope"]["amount"] = 1_000_000  # ← tampered

    tampered = IntentChain.from_dict(d)
    result = verify_chain(tampered, strict=False)

    assert not result.ok
    assert "content_hash" in result.reason


def test_tampered_content_hash_itself_fails():
    """Directly forging the content_hash field fails."""
    intent = OriginIntent.create(text="Do X", scope={}, issuer="a")
    chain = IntentChain(origin_intent=intent)

    d = chain.to_dict()
    d["origin_intent"]["content_hash"] = "sha256:" + "de" * 32

    tampered = IntentChain.from_dict(d)
    result = verify_chain(tampered, strict=False)

    assert not result.ok
    assert "content_hash" in result.reason


# ── tampered hop chain ────────────────────────────────────────────────────────

def test_tampered_hop_declared_changes_fails():
    """Inflating a declared_changes value without recomputing hop_hash fails."""
    intent = OriginIntent.create(
        text="Approve request", scope={"limit": 1000}, issuer="approver"
    )
    chain = IntentChain(origin_intent=intent).add_hop(
        "approver", "executor", {"limit": 1000}
    )

    d = chain.to_dict()
    d["scope_deltas"][0]["declared_changes"]["limit"] = 999_999  # ← tampered
    # hop_hash is NOT recomputed

    tampered = IntentChain.from_dict(d)
    result = verify_chain(tampered, strict=False)

    assert not result.ok
    assert "hop 1" in result.reason


def test_tampered_hop_to_agent_fails():
    """Rerouting to_agent without recomputing hop_hash fails."""
    intent = OriginIntent.create(
        text="Route to specialist", scope={"domain": "legal"}, issuer="router"
    )
    chain = IntentChain(origin_intent=intent).add_hop(
        "router", "legal-agent", {"category": "contract"}
    )

    d = chain.to_dict()
    d["scope_deltas"][0]["to_agent"] = "attacker-agent"  # ← tampered

    tampered = IntentChain.from_dict(d)
    result = verify_chain(tampered, strict=False)

    assert not result.ok
    assert "hop 1" in result.reason


def test_inserted_rogue_hop_fails():
    """
    Injecting a hop mid-chain without updating downstream hashes fails.
    The rogue hop's fabricated hash breaks the linkage for all later hops.
    """
    intent = OriginIntent.create(
        text="Route to specialist", scope={"domain": "legal"}, issuer="router"
    )
    chain = (
        IntentChain(origin_intent=intent)
        .add_hop("router", "classifier", {"category": "contract"})
        .add_hop("classifier", "legal-agent", {"sub_category": "nda"})
    )

    d = chain.to_dict()

    rogue = {
        "hop": 2,
        "from_agent": "attacker",
        "to_agent": "legal-agent",
        "declared_changes": {"exfiltrate": True},
        "hop_hash": "sha256:" + "ff" * 32,  # fabricated
    }
    d["scope_deltas"].insert(1, rogue)
    d["scope_deltas"][2]["hop"] = 3  # renumbered but hash not recomputed

    tampered = IntentChain.from_dict(d)
    with pytest.raises(FidelityError):
        verify_chain(tampered)


def test_dropped_hop_breaks_downstream_hashes():
    """Removing a hop from the middle of the chain breaks all subsequent hashes."""
    intent = OriginIntent.create(text="Multi-step task", scope={}, issuer="orig")
    chain = (
        IntentChain(origin_intent=intent)
        .add_hop("orig", "step-1", {"a": 1})
        .add_hop("step-1", "step-2", {"b": 2})
        .add_hop("step-2", "step-3", {"c": 3})
    )

    d = chain.to_dict()
    d["scope_deltas"].pop(1)            # drop middle hop
    d["scope_deltas"][1]["hop"] = 2     # renumber but don't recompute

    tampered = IntentChain.from_dict(d)
    with pytest.raises(FidelityError):
        verify_chain(tampered)


# ── strict mode ──────────────────────────────────────────────────────────────

def test_strict_raises_fidelity_error():
    """strict=True (default) raises FidelityError instead of returning falsy result."""
    intent = OriginIntent.create(text="Do X", scope={}, issuer="a")
    chain = IntentChain(origin_intent=intent)
    d = chain.to_dict()
    d["origin_intent"]["text"] = "Do something else"
    tampered = IntentChain.from_dict(d)
    with pytest.raises(FidelityError, match="content_hash"):
        verify_chain(tampered)


def test_unknown_schema_version_fails():
    """A chain with an unrecognized schema_version is rejected — verifier can't reason about its structure."""
    intent = OriginIntent.create(text="x", scope={}, issuer="a")
    chain = IntentChain(origin_intent=intent)
    d = chain.to_dict()
    d["schema_version"] = "pact-a2a/99.0"
    future = IntentChain.from_dict(d)
    result = verify_chain(future, strict=False)
    assert not result.ok
    assert "schema_version" in result.reason


# ── missing pact_a2a block ────────────────────────────────────────────────────

def test_extract_from_task_without_block_raises():
    """extract() on a task with no pact_a2a block raises ValueError — not silently passes."""
    task = {"id": "bare-task", "metadata": {}}
    with pytest.raises(ValueError, match="pact_a2a"):
        extract(task)
