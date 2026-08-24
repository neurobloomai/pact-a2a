# Changelog

## v0.2.1 — 2026-08-24 (current)

**A2A 1.0 conformance fix: Protobuf Struct int→float coercion**

`google.protobuf.Struct` (the type A2A 1.0 uses for `Task.metadata`) stores every JSON
number as `float64`. A Python `int` `100` survives A2A transport as `100.0`, which changed
the canonical JSON string and broke every hash downstream — `verify_chain` would return
`ok=False` on a legitimate unmodified chain received over A2A.

- **`_normalize_numbers(obj)`** added to `primitives.py`: recursively converts
  whole-number floats (`x.is_integer() and abs(x) < 2**53`) back to `int` before
  hashing. `sort_keys=True` in `json.dumps` already handles key-order changes.
- **`_canonical_hash`** updated to call `_normalize_numbers` before serialization.
- **`_payload_bytes`** in `receipts.py` updated the same way — Ed25519 receipt signatures
  now survive Protobuf Struct round-trips.
- **`tests/test_conformance_a2a.py`** added: 8 conformance tests against `a2a-sdk ≥ 1.0`,
  covering int coercion, mixed types, edge cases, tamper detection post-transport, and
  receipt signing/verification across A2A transport. Skipped automatically if `a2a-sdk`
  not installed. Run with `.venv-a2a/bin/python -m pytest tests/test_conformance_a2a.py -v`.

## v0.2.0 — 2026-08-24

Intent receipts: signed, auditor-portable attestation of a full chain. An auditor
needs only the issuer's public key — no access to the original task, the PACT-AX
server, or any private key.

**`pact_a2a/receipts.py`** (`pip install "pact-a2a[receipts]"`)

- `issue_receipt(chain, private_key, *, issuer_key_id, trust_client)` — produces an
  `IntentReceipt` by signing `canonical(chain + trust_snapshot + issued_at)` with Ed25519
- `verify_receipt(receipt, public_key, *, strict=True)` — two independent checks:
  `verify_chain` on the embedded chain, then Ed25519 signature; failures accumulate
  in `VerificationResult.failures`; raises `FidelityError` by default
- `TrustSnapshot` — per-hop trust score from PACT-AX, captured at receipt-generation
  time and included in the signed payload; tampering with a recorded score breaks the sig
- `IntentReceipt` — full receipt dataclass with `to_dict` / `from_dict` for storage and transport
- Trust client is optional — receipts work without PACT-AX; unavailable scores fall back
  to 0.5 neutral rather than failing issuance

**`pact_a2a/keys.py`**

- `generate_keypair()` → `(Ed25519PrivateKey, Ed25519PublicKey)`
- `private_key_to/from_hex`, `public_key_to/from_hex` — 32-byte raw key serialization
- `key_fingerprint(public_key)` → SHA-256 hex of raw public key bytes; use as `issuer_key_id`

## v0.1.0 — 2026-08-17

Initial release.

- `OriginIntent` / `ScopeDelta` / `IntentChain` primitives — intent envelope with
  content-hashed origin and hash-chained scope deltas
- `verify_chain` — verifies origin hash, hop chain linkage, and optional scope fidelity;
  raises `FidelityError` by default (`strict=True`)
- `FidelityError` exception — loud by design; use `strict=False` to inspect
  `VerificationResult.failures` programmatically
- `attach` / `extract` — attach an `IntentChain` to `Task.metadata["pact_a2a"]` and
  recover it; `attach` raises `FidelityError` if an envelope already exists
  (reconstruction guard — origin_intent is attached once, never reconstructed)
- `handoff_state` / `unwrap_task` — pact-ax-client state_data wrapper
- `schema_version` validation — unrecognized versions fail immediately
- `py.typed` marker for mypy compatibility
- Zero runtime dependencies — `pact-ax-client` and `pact-protocol` are optional
  extras (`pip install pact-a2a[pact-ax]`)
