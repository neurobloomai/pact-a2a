# Changelog

## v0.2.0 — planned

- Exportable intent receipts: signed, auditor-portable attestation of the full chain
- PACT-AX trust decay integration: trust scores from pact-ax-client flow through the fidelity layer

## v0.1.0 — 2026-08-17 (current)

Initial release.

- `OriginIntent` / `ScopeDelta` / `IntentChain` primitives — intent envelope with content-hashed origin and hash-chained scope deltas
- `verify_chain` — verifies origin hash, hop chain linkage, and optional scope fidelity; raises `FidelityError` by default (`strict=True`)
- `FidelityError` exception — loud by design; use `strict=False` to inspect `VerificationResult.failures` programmatically
- `attach` / `extract` — attach an `IntentChain` to `Task.metadata["pact_a2a"]` and recover it; `attach` raises `FidelityError` if an envelope already exists (reconstruction guard)
- `handoff_state` / `unwrap_task` — pact-ax-client state_data wrapper
- `schema_version` validation — unrecognized versions fail immediately rather than proceeding with unknowable structure
- `py.typed` marker for mypy compatibility
- `pact-ax-client` and `pact-protocol` moved to optional extra (`pip install pact-a2a[pact-ax]`)
