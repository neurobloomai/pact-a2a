# pact-a2a

> **Authorization is solved. Fidelity isn't.**

A thin Python adapter that makes PACT-AX the intent-fidelity layer for A2A 1.0 task handoffs.

Signed Agent Cards answer *who may act*. `pact-a2a` answers *whether intent traveled intact*.

---

## The problem

A2A Agent Cards tell you whether an agent is authorized. They don't tell you whether the original intent survived the handoff chain. A trusted, signed agent can still act on a quietly widened scope — no protocol violation, no detectable signature failure. The authorization layer has no view of this.

## The primitive

`origin_intent` is **referenced, never reconstructed** — an immutable record of the originating agent's intent, content-hashed at creation and carried alongside the A2A task object through every hop.

Explicit `scope_deltas` document every intentional scope change per hop. `verify_chain` recomputes the hash chain and checks declared effective scope against what the acting agent claims. Any undeclared divergence fails — even when Agent Card signatures are valid.

---

## Where it attaches

`origin_intent` lives in `Task.metadata["pact_a2a"]` — A2A's sanctioned `google.protobuf.Struct` extension point:

```
Task.metadata["pact_a2a"]
  ├── schema_version              "pact-a2a/1.0"
  ├── origin_intent
  │     ├── content_hash          sha256(text + scope + issuer + issued_at)
  │     ├── text                  human-readable intent statement
  │     ├── scope                 Dict — initial authorized scope
  │     ├── issuer                originating agent_id
  │     └── issued_at             ISO 8601 — set once, never updated
  └── scope_deltas[]              appended per hop, never rewritten
        ├── hop                   1-based index
        ├── from_agent / to_agent
        ├── declared_changes      what scope changed and why
        └── hop_hash              sha256(prev_hash + this hop's fields)
```

Declare the extension in your AgentCard:
```json
{ "capabilities": { "extensions": ["https://pact-a2a.neurobloom.ai/v1"] } }
```

---

## Installation

```bash
pip install pact-a2a                    # core — no runtime dependencies
pip install "pact-a2a[receipts]"        # + Ed25519 receipt signing/verification
pip install "pact-a2a[pact-ax]"         # + pact-ax-client integration
```

---

## Quick start

```python
from pact_a2a import FidelityError, OriginIntent, IntentChain, attach, extract, verify_chain

# 1. Originating agent issues intent — once, immutable
#    attach() raises FidelityError if an envelope already exists (reconstruction guard)
intent = OriginIntent.create(
    text="Summarize the Q3 report",
    scope={"document": "q3-report.pdf", "output": "summary"},
    issuer="orchestrator-agent",
)
task = {"id": "task-001", "status": {"state": "WORKING"}, "metadata": {}}
task = attach(task, IntentChain(origin_intent=intent))

# 2. Delegating hop: extract chain, declare scope change, attach to outbound task
chain = extract(task).add_hop(
    from_agent="orchestrator-agent",
    to_agent="summarizer-agent",
    declared_changes={"output_format": "bullet_points"},
)
outbound = {"id": "task-002", "status": {"state": "WORKING"}, "metadata": {}}
outbound = attach(outbound, chain)

# 3. Receiving agent verifies — raises FidelityError by default if anything is wrong
verify_chain(extract(outbound), claimed_scope=chain.effective_scope())  # ✓ or raises

# inspect failures without raising:
result = verify_chain(extract(outbound), claimed_scope=chain.effective_scope(), strict=False)
if not result.ok:
    print(result.failures)  # list of all failure strings
```

---

## API

### `verify_chain(chain, *, claimed_scope=None, strict=True)`

Verifies an `IntentChain` in four steps:

1. `schema_version` — unrecognized versions fail immediately; future structure is unknowable
2. `origin_intent.content_hash` — recomputed and compared; any field mutation fails
3. Hop chain — each `hop_hash` is recomputed from `prev_hash + hop fields`; broken at the first bad link
4. `claimed_scope` (optional) — must equal `chain.effective_scope()`; undeclared additions or value changes fail

**`strict=True` (default):** raises `FidelityError` on the first failure group. Right for production — a silent fidelity failure is worse than a noisy one.

**`strict=False`:** returns a `VerificationResult` for programmatic inspection.

```python
result = verify_chain(chain, strict=False)
result.ok        # bool
result.failures  # list of failure strings (empty when ok)
result.reason    # first failure string, or None (backward-compatible shorthand)
```

### `attach(task, chain)` / `extract(task)`

`attach` returns a shallow copy of `task` with the chain written into `task["metadata"]["pact_a2a"]`. Raises `FidelityError` if an envelope is already present — `origin_intent` is attached once at origin and never reconstructed.

`extract` recovers the chain from `task["metadata"]["pact_a2a"]`. Raises `ValueError` if the key is absent (chain was stripped in transit — treat as fidelity failure).

### `FidelityError`

Raised by `verify_chain(strict=True)` and `attach()` (re-attachment attempt). Subclass of `Exception`. Import from `pact_a2a` directly.

---

## Receipts

An `IntentReceipt` is a signed, self-contained proof of a chain that can be verified
independently — by an auditor, a compliance system, or any downstream consumer — with
only the issuer's public key. No access to the original task, no PACT-AX server, no
private key required.

```bash
pip install "pact-a2a[receipts]"
```

```python
from pact_a2a.keys import generate_keypair, key_fingerprint
from pact_a2a.receipts import issue_receipt, verify_receipt

private_key, public_key = generate_keypair()

# Issue: sign the verified chain
verify_chain(chain)  # verify first — issue_receipt does not call this itself
receipt = issue_receipt(
    chain,
    private_key,
    issuer_key_id=key_fingerprint(public_key),
)

# Verify: auditor only needs the public key — raises FidelityError if anything is wrong
verify_receipt(receipt, public_key)

# Inspect failures without raising:
result = verify_receipt(receipt, public_key, strict=False)
if not result.ok:
    print(result.failures)
```

### With PACT-AX trust scores

When a `trust_client` is provided, `issue_receipt` queries PACT-AX for the trust score
of each hop's agent at receipt-generation time and embeds a `TrustSnapshot` per hop.
Trust scores are part of the signed payload — inflating or deflating a recorded score
after signing breaks the signature.

```python
from pact_ax_client import Agent
agent = Agent("issuer", base_url="http://localhost:8000")

receipt = issue_receipt(chain, private_key, trust_client=agent.trust)
# receipt.trust_snapshot — list of TrustSnapshot(hop, agent_id, score, snapshotted_at)
```

Trust client is optional. If PACT-AX is unreachable for a given hop, the score falls
back to 0.5 (neutral) rather than failing issuance.

### Transport

Receipts serialize to plain dicts — store in a database, write to JSON, send over HTTP:

```python
import json

blob = json.dumps(receipt.to_dict())
restored = IntentReceipt.from_dict(json.loads(blob))
verify_receipt(restored, public_key)  # still verifies after roundtrip
```

### Receipt structure

```
IntentReceipt
  ├── schema_version         "pact-a2a-receipt/1.0"
  ├── chain                  full IntentChain (origin_intent + scope_deltas)
  ├── trust_snapshot[]       per-hop PACT-AX score at issuance time (empty without trust_client)
  │     ├── hop              matches the corresponding ScopeDelta
  │     ├── agent_id         to_agent of that hop
  │     ├── score            0.0–1.0
  │     └── snapshotted_at   ISO 8601
  ├── issued_at              ISO 8601
  ├── issuer_key_id          fingerprint of the signing key (use keys.key_fingerprint())
  └── signature              hex Ed25519 sig over canonical(chain + trust_snapshot + issued_at)
```

### Key helpers — `pact_a2a.keys`

```python
from pact_a2a.keys import (
    generate_keypair,        # () → (Ed25519PrivateKey, Ed25519PublicKey)
    private_key_to_hex,      # serialize to 64-char hex string
    private_key_from_hex,    # load from hex
    public_key_to_hex,       # serialize to 64-char hex string
    public_key_from_hex,     # load from hex
    key_fingerprint,         # SHA-256 of raw public key bytes → 64-char hex
)
```

`key_fingerprint` is the canonical value to pass as `issuer_key_id`. Auditors use it to
look up the corresponding public key in a key registry.

---

## pact-ax-client integration

```bash
pip install "pact-a2a[pact-ax]"
```

```python
from pact_ax_client import Agent
from pact_a2a import FidelityError, attach, extract, handoff_state, unwrap_task, verify_chain

agent = Agent("orchestrator", base_url="http://localhost:8000")

# Send: wrap the annotated A2A task as state_data
agent.handoff("summarizer-agent", state_data=handoff_state(task))

# Receive: unwrap and verify — raises FidelityError if chain is broken
received_task = unwrap_task(received_state_data)
verify_chain(extract(received_task))
```

---

## Verification guarantees

**Chain (`verify_chain`)**

| Attack | How it's caught |
|--------|-----------------|
| `origin_intent.text` rewritten | `content_hash` recomputed — mismatch |
| `origin_intent.scope` widened | `content_hash` recomputed — mismatch |
| Hop `declared_changes` inflated | `hop_hash` recomputed — mismatch |
| Rogue hop inserted mid-chain | Downstream `hop_hash` linkage breaks |
| Undeclared scope used by agent | `claimed_scope ≠ effective_scope(chain)` |
| Unknown `schema_version` | Rejected immediately — verifier can't reason about future structure |

**Receipt (`verify_receipt`)**

| Attack | How it's caught |
|--------|-----------------|
| Any chain mutation post-signing | Ed25519 sig over canonical chain — mismatch |
| Trust score inflated/deflated post-signing | Score is part of the signed payload — sig breaks |
| Receipt issued by wrong key | Ed25519 verification fails with the correct public key |
| Chain and receipt disagree | `verify_chain` runs independently on the embedded chain |

---

## Design constraints

- **Model-agnostic** — no LLM calls, no inference dependency
- **Deterministic** — same input always produces the same hash
- **No runtime dependencies** — core is pure stdlib; pact-ax-client is an optional extra
- **No forks** — wraps A2A via `Task.metadata`, does not modify the spec
- **Loud by default** — `verify_chain` raises `FidelityError` unless you opt into `strict=False`

---

## Running tests

```bash
# Core test suite (Python ≥ 3.9, no a2a-sdk needed)
pip install -e ".[dev]"
pytest -v

# A2A 1.0 conformance suite (requires Python ≥ 3.10 and a2a-sdk)
uv venv .venv-a2a --python 3.11
uv pip install "a2a-sdk[all]" --python .venv-a2a/bin/python
uv pip install pytest --python .venv-a2a/bin/python
.venv-a2a/bin/python -m pytest tests/test_conformance_a2a.py -v
```

The conformance suite tests that chains and receipts survive A2A 1.0 Protobuf Struct
serialization with hashes intact — covering int→float coercion, mixed types, and
tamper detection across real SDK transport.


---

## Positioning

A2A 1.0 makes agents *able* to hand off; `pact-a2a` makes the handoff *worth trusting*. It is the safety pin between the two layers — holds both together, pierces neither.

The layering is complementary, not rivalrous:

| Layer | Question it answers | Time horizon |
|-------|--------------------|--------------|
| A2A 1.0 | Can these agents discover each other and hand off? | Interop |
| Signed Agent Cards | Is the counterparty authentic? | A moment |
| pact-a2a / PACT-AX | Did intent travel intact — and is the counterparty still worth routing to? | Duration |

A chain can be fully authorized at every hop and still fail fidelity verification here. That is not an edge case — it is the entire point of the partition.

## What is guaranteed — and what is not

`verify_chain` proves the **record** is intact: origin unmutated, every scope change declared, no hops inserted, reordered, or dropped. `verify_receipt` proves the record was **signed by the issuer's key** and that no field — including embedded trust scores — was altered after signing.

What neither proves: that an agent's *behavior* matched its declared delta. A hop can declare honestly and act otherwise. The hash chain and the receipt catch tampering with the record; they cannot catch an agent that records accurately and then does something different. That gap is where PACT-AX trust decay and runtime behavioral attestation attach — trust scores in the receipt are a snapshot of confidence at issuance time, not a guarantee of what the agent did.

Read the guarantee precisely: tampering fails loudly; lying about the future is a different layer's problem.

## Why the core is cheap to run

Verification is pure hashing — no LLM calls, no inference, no metered tokens. In a world where every agent hop burns compute, the fidelity layer riding alongside costs pennies. Intelligence is metered; integrity shouldn't be.

## Roadmap

- **v0.1** — intent envelope, hash-chained scope deltas, loud verification
- **v0.2** — Ed25519-signed intent receipts, PACT-AX trust snapshot per hop
- **v0.2.1** — A2A 1.0 conformance: Protobuf Struct int→float coercion fix, conformance test suite *(current)*

---

## License

MIT — see [LICENSE](LICENSE)
