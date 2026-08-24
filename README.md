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
pip install pact-a2a
```

Core has **no runtime dependencies** — pure stdlib. For pact-ax-client integration:

```bash
pip install "pact-a2a[pact-ax]"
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

| Attack | How it's caught |
|--------|-----------------|
| `origin_intent.text` rewritten | `content_hash` recomputed — mismatch |
| `origin_intent.scope` widened | `content_hash` recomputed — mismatch |
| Hop `declared_changes` inflated | `hop_hash` recomputed — mismatch |
| Rogue hop inserted mid-chain | Downstream `hop_hash` linkage breaks |
| Undeclared scope used by agent | `claimed_scope ≠ effective_scope(chain)` |
| Unknown `schema_version` | Rejected immediately — verifier can't reason about future structure |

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
pip install -e ".[dev]"
pytest -v
```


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

`verify_chain` proves the **record** is intact: origin unmutated, every scope change declared, no hops inserted, reordered, or dropped. It does **not** prove an agent's *behavior* matched its declared delta — a hop can declare honestly and act otherwise. Behavioral attestation is the seam where PACT-AX trust scoring and runtime verification attach (planned, v0.2). Read the guarantee precisely: tampering fails loudly; lying about the future is a different layer's problem.

## Why the core is cheap to run

Verification is pure hashing — no LLM calls, no inference, no metered tokens. In a world where every agent hop burns compute, the fidelity layer riding alongside costs pennies. Intelligence is metered; integrity shouldn't be.

## Roadmap

- **v0.1** — intent envelope, hash-chained scope deltas, loud verification *(current)*
- **v0.2** — exportable intent receipts (signed, auditor-portable attestation of the full chain), PACT-AX trust decay integration
- **Later** — conformance cases against A2A 1.0 reference implementations

---

## License

MIT — see [LICENSE](LICENSE)
