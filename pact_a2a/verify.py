"""
pact_a2a/verify.py

FidelityError    — raised on strict verification failure.
VerificationResult — inspectable verdict from verify_chain.
verify_chain     — single verification entry point.

Four checks in order:
  1. schema_version — unrecognized versions fail immediately (structure unknowable)
  2. origin_intent.content_hash matches recomputed hash over its own fields
  3. Each hop_hash chains correctly from its predecessor — broken at first bad link
  4. If claimed_scope is provided, it must equal effective_scope(chain)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .primitives import IntentChain, _canonical_hash

SUPPORTED_SCHEMA_VERSIONS = {"pact-a2a/1.0"}


class FidelityError(Exception):
    """Raised by verify_chain(strict=True) when integrity or fidelity fails.

    Loud by design: a silent fidelity failure is worse than a noisy one.
    """


@dataclass
class VerificationResult:
    ok: bool
    failures: List[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.ok

    @property
    def reason(self) -> Optional[str]:
        """First failure string — backward-compatible with callers that check .reason."""
        return self.failures[0] if self.failures else None


def verify_chain(
    chain: IntentChain,
    *,
    claimed_scope: Optional[Dict[str, Any]] = None,
    strict: bool = True,
) -> VerificationResult:
    """
    Verify an IntentChain for hash integrity and optional scope fidelity.

    Parameters
    ----------
    chain : IntentChain
        The chain to verify (usually extracted from Task.metadata["pact_a2a"]).
    claimed_scope : dict, optional
        The scope the acting agent says it operated under. Pass
        chain.effective_scope() on the honest path; pass the agent's actual
        operating scope to catch undeclared expansions.
    strict : bool, default True
        If True, raise FidelityError on the first detected failure instead of
        returning a falsy VerificationResult. Loud is the right default for
        production code. Pass strict=False to inspect failures programmatically.

    Returns
    -------
    VerificationResult
        .ok is True iff all checks pass. .failures lists every reason a check
        failed. .reason returns the first failure string (backward-compatible).

    Raises
    ------
    FidelityError
        When strict=True and any check fails.
    """
    failures: List[str] = []

    # ── 0. Schema version ──────────────────────────────────────────────────────
    if chain.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        failures.append(
            f"unrecognized schema_version '{chain.schema_version}' "
            f"— this verifier supports: {sorted(SUPPORTED_SCHEMA_VERSIONS)}"
        )
        # Can't reason about the rest of the structure — bail early.
        result = VerificationResult(ok=False, failures=failures)
        if strict:
            raise FidelityError(failures[0])
        return result

    # ── 1. Verify origin_intent content_hash ─────────────────────────────────
    oi = chain.origin_intent
    expected_origin_hash = _canonical_hash(
        {"text": oi.text, "scope": oi.scope, "issuer": oi.issuer, "issued_at": oi.issued_at}
    )
    if oi.content_hash != expected_origin_hash:
        failures.append(
            f"origin_intent content_hash mismatch "
            f"(stored={oi.content_hash[:20]}… computed={expected_origin_hash[:20]}…)"
        )

    # ── 2. Verify hop chain (sequential numbering + hash linkage) ────────────
    prev_hash = oi.content_hash
    for i, delta in enumerate(chain.scope_deltas):
        expected_hop = i + 1
        if delta.hop != expected_hop:
            failures.append(
                f"hop numbering gap at index {i}: "
                f"expected hop {expected_hop}, got {delta.hop}"
            )
            break  # downstream hops would cascade — stop here
        expected_hop_hash = _canonical_hash(
            {
                "prev_hash": prev_hash,
                "hop": delta.hop,
                "from_agent": delta.from_agent,
                "to_agent": delta.to_agent,
                "declared_changes": delta.declared_changes,
            }
        )
        if delta.hop_hash != expected_hop_hash:
            failures.append(
                f"hop {delta.hop} hash mismatch — chain broken at "
                f"{delta.from_agent}→{delta.to_agent} "
                f"(stored={delta.hop_hash[:20]}… computed={expected_hop_hash[:20]}…)"
            )
            break  # downstream hashes are also invalid — stop here
        prev_hash = delta.hop_hash

    # ── 3. Scope fidelity check ───────────────────────────────────────────────
    if claimed_scope is not None:
        effective = chain.effective_scope()
        if claimed_scope != effective:
            extra = {
                k: v for k, v in claimed_scope.items()
                if k not in effective or effective[k] != v
            }
            missing = {k: v for k, v in effective.items() if k not in claimed_scope}
            detail = []
            if extra:
                detail.append(f"undeclared additions/changes: {extra}")
            if missing:
                detail.append(f"missing from claim: {missing}")
            failures.append(
                "claimed scope diverges from declared chain — "
                "undeclared changes detected: " + "; ".join(detail)
            )

    ok = len(failures) == 0
    result = VerificationResult(ok=ok, failures=failures)
    if strict and not ok:
        raise FidelityError("; ".join(failures))
    return result
