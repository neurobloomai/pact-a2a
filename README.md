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

Requires `pact-ax-client` and `pact-protocol` (both on PyPI).

---

## Quick start

```python
from pact_a2a import OriginIntent, IntentChain, attach, extract, verify_chain

# 1. Originating agent issues intent — once, immutable
intent = OriginIntent.create(
    text="Summarize the Q3 report",
    scope={"document": "q3-report.pdf", "output": "summary"},
    issuer="orchestrator-agent",
)
chain = IntentChain(origin_intent=intent)

# 2. Attach to A2A task before handoff
task = {"id": "task-001", "status": {"state": "WORKING"}, "metadata": {}}
task = attach(task, chain)

# 3. Each delegating hop declares its scope change
chain = extract(task).add_hop(
    from_agent="orchestrator-agent",
    to_agent="summarizer-agent",
    declared_changes={"output_format": "bullet_points"},
)
task = attach(task, chain)

# 4. Receiving agent verifies — hash integrity + scope fidelity
result = verify_chain(extract(task), claimed_scope=chain.effective_scope())
assert result.ok  # ✓ chain intact, scope declared
```

---

## pact-ax-client integration

```python
from pact_ax_client import Agent
from pact_a2a import attach, extract, handoff_state, unwrap_task, verify_chain

agent = Agent("orchestrator", base_url="http://localhost:8000")

# Send: wrap the annotated A2A task as state_data
result = agent.handoff("summarizer-agent", state_data=handoff_state(task))

# Receive: unwrap and verify before acting
received_task = unwrap_task(received_state_data)
chain = extract(received_task)
assert verify_chain(chain).ok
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

---

## Design constraints

- **Model-agnostic** — no LLM calls, no inference dependency
- **Deterministic** — same input always produces the same hash
- **No forks** — wraps A2A via `Task.metadata`, does not modify the spec
- **No duplicated primitives** — transport and trust via `pact-ax-client`; PACT envelope semantics via `pact-protocol`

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
