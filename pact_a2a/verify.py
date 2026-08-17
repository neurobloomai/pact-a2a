"""
pact_a2a/verify.py

verify_chain — the single verification entry point.

Three checks in order:
  1. origin_intent.content_hash matches recomputed hash over its own fields
  2. Each hop_hash is sha256(prev_hash + that hop's declared fields) — any
     break in the chain, any tampered field, any inserted/reordered hop fails here
  3. If claimed_scope is provided, it must equal effective_scope(chain) —
     any scope the acting agent used but didn't declare as a delta fails here,
     even when Agent Card signatures over the task are valid
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

from .primitives import IntentChain, _canonical_hash


@dataclass
class VerificationResult:
    ok: bool
    reason: Optional[str] = None

    def __bool__(self) -> bool:
        return self.ok


def verify_chain(
    chain: IntentChain,
    *,
    claimed_scope: Optional[Dict[str, Any]] = None,
) -> VerificationResult:
    """
    Verify an IntentChain for hash integrity and optional scope fidelity.

    Parameters
    ----------
    chain : IntentChain
        The chain to verify (usually extracted from Task.metadata["pact_a2a"]).
    claimed_scope : dict, optional
        The scope the acting agent says it operated under.
        Pass chain.effective_scope() on the honest path; pass the agent's
        actual operating scope to catch undeclared expansions.

    Returns
    -------
    VerificationResult
        .ok = True if all checks pass; .reason explains any failure.
    """

    # ── 1. Verify origin_intent content_hash ─────────────────────────────────
    oi = chain.origin_intent
    expected_origin_hash = _canonical_hash(
        {
            "text": oi.text,
            "scope": oi.scope,
            "issuer": oi.issuer,
            "issued_at": oi.issued_at,
        }
    )
    if oi.content_hash != expected_origin_hash:
        return VerificationResult(
            ok=False,
            reason=(
                f"origin_intent content_hash mismatch "
                f"(stored={oi.content_hash[:20]}… "
                f"computed={expected_origin_hash[:20]}…)"
            ),
        )

    # ── 2. Verify hop chain (sequential numbering + hash linkage) ────────────
    prev_hash = oi.content_hash
    for i, delta in enumerate(chain.scope_deltas):
        expected_hop = i + 1
        if delta.hop != expected_hop:
            return VerificationResult(
                ok=False,
                reason=(
                    f"hop numbering gap at index {i}: "
                    f"expected hop {expected_hop}, got {delta.hop}"
                ),
            )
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
            return VerificationResult(
                ok=False,
                reason=(
                    f"hop {delta.hop} hash mismatch — chain broken at "
                    f"{delta.from_agent}→{delta.to_agent} "
                    f"(stored={delta.hop_hash[:20]}… "
                    f"computed={expected_hop_hash[:20]}…)"
                ),
            )
        prev_hash = delta.hop_hash

    # ── 3. Scope fidelity check ───────────────────────────────────────────────
    if claimed_scope is not None:
        effective = chain.effective_scope()
        if claimed_scope != effective:
            extra = {k: v for k, v in claimed_scope.items() if k not in effective or effective[k] != v}
            missing = {k: v for k, v in effective.items() if k not in claimed_scope}
            detail = []
            if extra:
                detail.append(f"undeclared additions/changes: {extra}")
            if missing:
                detail.append(f"missing from claim: {missing}")
            return VerificationResult(
                ok=False,
                reason=(
                    "claimed scope diverges from declared chain — "
                    "undeclared changes detected: " + "; ".join(detail)
                ),
            )

    return VerificationResult(ok=True)
