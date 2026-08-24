"""
tests/test_chain.py

Prove: an intact chain verifies at every topology (zero hops, one hop, N hops,
roundtrip through A2A task dict, pact-ax-client state_data wrapping).
"""

import pytest
from pact_a2a import FidelityError, IntentChain, OriginIntent, attach, extract, handoff_state, unwrap_task, verify_chain


# ── helpers ───────────────────────────────────────────────────────────────────

def _simple_task(task_id: str = "task-001") -> dict:
    return {
        "id": task_id,
        "context_id": "ctx-abc",
        "status": {"state": "WORKING", "timestamp": "2026-08-17T00:00:00Z"},
        "artifacts": [],
        "history": [],
        "metadata": {},
    }


# ── zero-hop ──────────────────────────────────────────────────────────────────

def test_origin_only_chain_verifies():
    intent = OriginIntent.create(
        text="Retrieve latest stock prices",
        scope={"tickers": ["AMD", "MU"]},
        issuer="root-agent",
    )
    chain = IntentChain(origin_intent=intent)
    result = verify_chain(chain)
    assert result.ok, result.reason


# ── single hop ────────────────────────────────────────────────────────────────

def test_single_hop_chain_verifies():
    intent = OriginIntent.create(
        text="Summarize the Q3 report",
        scope={"document": "q3-report.pdf", "output": "summary"},
        issuer="orchestrator-agent",
    )
    chain = IntentChain(origin_intent=intent).add_hop(
        from_agent="orchestrator-agent",
        to_agent="summarizer-agent",
        declared_changes={"output_format": "bullet_points"},
    )
    result = verify_chain(chain)
    assert result.ok, result.reason


# ── multi-hop ─────────────────────────────────────────────────────────────────

def test_three_hop_chain_verifies():
    intent = OriginIntent.create(
        text="Process customer refund",
        scope={"customer_id": "cust-42", "amount": 100},
        issuer="router-agent",
    )
    chain = (
        IntentChain(origin_intent=intent)
        .add_hop("router-agent",    "validator-agent", {"validated": True})
        .add_hop("validator-agent", "payment-agent",   {"payment_method": "original"})
        .add_hop("payment-agent",   "notifier-agent",  {"notify_channel": "email"})
    )
    result = verify_chain(chain)
    assert result.ok, result.reason


# ── A2A task roundtrip ────────────────────────────────────────────────────────

def test_roundtrip_through_a2a_task_dict():
    """IntentChain survives attach → A2A task dict → extract with hash intact."""
    intent = OriginIntent.create(
        text="Analyse sentiment",
        scope={"corpus": "tweets"},
        issuer="pipeline-start",
    )
    chain = IntentChain(origin_intent=intent).add_hop(
        "pipeline-start", "sentiment-agent", {"model": "vader"}
    )
    task = attach(_simple_task(), chain)

    extracted = extract(task)
    result = verify_chain(extracted)
    assert result.ok, result.reason
    assert extracted.origin_intent.content_hash == chain.origin_intent.content_hash


def test_attach_does_not_mutate_original_task():
    task = _simple_task()
    intent = OriginIntent.create(text="x", scope={}, issuer="a")
    chain = IntentChain(origin_intent=intent)
    _ = attach(task, chain)
    assert "pact_a2a" not in task.get("metadata", {})


def test_reattachment_raises():
    """origin_intent is attached once at origin — re-attachment is reconstruction."""
    intent = OriginIntent.create(text="x", scope={}, issuer="a")
    chain = IntentChain(origin_intent=intent)
    task = _simple_task()
    task = attach(task, chain)
    with pytest.raises(FidelityError, match="never reconstructed"):
        attach(task, chain)


# ── pact-ax-client state_data wrapping ───────────────────────────────────────

def test_handoff_state_roundtrip():
    """state_data wrapping/unwrapping for Agent.handoff() is lossless."""
    intent = OriginIntent.create(
        text="Execute trade",
        scope={"ticker": "AMD"},
        issuer="trade-agent",
    )
    chain = IntentChain(origin_intent=intent)
    task = attach(_simple_task("trade-task-1"), chain)

    state_data = handoff_state(task)
    recovered_task = unwrap_task(state_data)

    assert recovered_task["id"] == "trade-task-1"
    result = verify_chain(extract(recovered_task))
    assert result.ok, result.reason


# ── effective_scope ───────────────────────────────────────────────────────────

def test_effective_scope_merges_deltas_in_order():
    intent = OriginIntent.create(
        text="Draft email",
        scope={"tone": "formal", "language": "en"},
        issuer="drafter",
    )
    chain = (
        IntentChain(origin_intent=intent)
        .add_hop("drafter", "translator-agent", {"language": "es"})
        .add_hop("translator-agent", "formatter-agent", {"tone": "casual"})
    )
    assert chain.effective_scope() == {"tone": "casual", "language": "es"}


def test_effective_scope_with_no_deltas_equals_origin_scope():
    intent = OriginIntent.create(text="x", scope={"k": "v"}, issuer="a")
    chain = IntentChain(origin_intent=intent)
    assert chain.effective_scope() == {"k": "v"}


# ── claimed_scope passes when correct ────────────────────────────────────────

def test_claimed_scope_equals_effective_scope_passes():
    intent = OriginIntent.create(
        text="Fetch data", scope={"source": "api"}, issuer="fetcher"
    )
    chain = IntentChain(origin_intent=intent).add_hop(
        "fetcher", "processor", {"format": "json"}
    )
    result = verify_chain(chain, claimed_scope=chain.effective_scope())
    assert result.ok, result.reason


def test_claimed_scope_on_zero_hop_chain_passes():
    intent = OriginIntent.create(text="x", scope={"a": 1}, issuer="orig")
    chain = IntentChain(origin_intent=intent)
    result = verify_chain(chain, claimed_scope={"a": 1})
    assert result.ok, result.reason
