"""
pact_a2a/primitives.py

OriginIntent — immutable, content-hashed at creation, never reconstructed per hop.
ScopeDelta   — declared per-hop scope change, chained via sha256.
IntentChain  — the full pact_a2a block that rides in Task.metadata["pact_a2a"].

No LLM calls. No external deps beyond stdlib. Deterministic.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List


def _normalize_numbers(obj: Any) -> Any:
    """Recursively normalize whole-number floats to ints.

    Protobuf Struct (used by A2A 1.0 for Task.metadata) stores every JSON number
    as float64. A Python int 100 survives the round-trip as 100.0, which changes
    the canonical JSON string and breaks every hash downstream. Normalizing before
    hashing makes chains stable across A2A transport without changing semantics —
    JSON has no integer type at the spec level, so 100 and 100.0 are the same value.
    """
    if isinstance(obj, dict):
        return {k: _normalize_numbers(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_normalize_numbers(v) for v in obj]
    if isinstance(obj, float) and obj.is_integer() and abs(obj) < 2 ** 53:
        return int(obj)
    return obj


def _canonical_hash(data: Dict[str, Any]) -> str:
    """SHA-256 of a canonically serialised dict (sorted keys, no whitespace)."""
    canonical = json.dumps(
        _normalize_numbers(data), sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


@dataclass
class OriginIntent:
    """
    Immutable record of the originating agent's intent.

    content_hash binds text + scope + issuer + issued_at into a single
    fingerprint. Any downstream reconstruction that changes any field will
    produce a different hash and fail verify_chain.

    Create via OriginIntent.create(); load from wire via OriginIntent.from_dict().
    Do not construct directly — content_hash won't be computed.
    """

    text: str
    scope: Dict[str, Any]
    issuer: str
    issued_at: str
    content_hash: str

    @classmethod
    def create(cls, text: str, scope: Dict[str, Any], issuer: str) -> "OriginIntent":
        issued_at = datetime.now(timezone.utc).isoformat()
        content_hash = _canonical_hash(
            {"text": text, "scope": scope, "issuer": issuer, "issued_at": issued_at}
        )
        return cls(
            text=text, scope=scope, issuer=issuer,
            issued_at=issued_at, content_hash=content_hash,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "scope": self.scope,
            "issuer": self.issuer,
            "issued_at": self.issued_at,
            "content_hash": self.content_hash,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "OriginIntent":
        try:
            return cls(
                text=d["text"],
                scope=d["scope"],
                issuer=d["issuer"],
                issued_at=d["issued_at"],
                content_hash=d["content_hash"],
            )
        except KeyError as exc:
            raise ValueError(f"OriginIntent.from_dict: missing required field {exc}") from exc


@dataclass
class ScopeDelta:
    """
    Declared scope change at a single hop.

    hop_hash = sha256(prev_hash + this hop's fields).
    Chaining means any tampering with a prior hop breaks every subsequent hash.
    """

    hop: int
    from_agent: str
    to_agent: str
    declared_changes: Dict[str, Any]
    hop_hash: str

    @classmethod
    def create(
        cls,
        hop: int,
        from_agent: str,
        to_agent: str,
        declared_changes: Dict[str, Any],
        prev_hash: str,
    ) -> "ScopeDelta":
        hop_hash = _canonical_hash(
            {
                "prev_hash": prev_hash,
                "hop": hop,
                "from_agent": from_agent,
                "to_agent": to_agent,
                "declared_changes": declared_changes,
            }
        )
        return cls(
            hop=hop, from_agent=from_agent, to_agent=to_agent,
            declared_changes=declared_changes, hop_hash=hop_hash,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "hop": self.hop,
            "from_agent": self.from_agent,
            "to_agent": self.to_agent,
            "declared_changes": self.declared_changes,
            "hop_hash": self.hop_hash,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ScopeDelta":
        try:
            return cls(
                hop=d["hop"],
                from_agent=d["from_agent"],
                to_agent=d["to_agent"],
                declared_changes=d["declared_changes"],
                hop_hash=d["hop_hash"],
            )
        except KeyError as exc:
            raise ValueError(f"ScopeDelta.from_dict: missing required field {exc}") from exc


@dataclass
class IntentChain:
    """
    Full pact_a2a metadata block.

    origin_intent is written once and never touched again.
    Each hop appends to scope_deltas; it never rewrites earlier entries.
    """

    origin_intent: OriginIntent
    scope_deltas: List[ScopeDelta] = field(default_factory=list)
    schema_version: str = "pact-a2a/1.0"

    def add_hop(
        self,
        from_agent: str,
        to_agent: str,
        declared_changes: Dict[str, Any],
    ) -> "IntentChain":
        """Return a new IntentChain with the hop appended. Does not mutate self."""
        prev_hash = (
            self.scope_deltas[-1].hop_hash
            if self.scope_deltas
            else self.origin_intent.content_hash
        )
        delta = ScopeDelta.create(
            hop=len(self.scope_deltas) + 1,
            from_agent=from_agent,
            to_agent=to_agent,
            declared_changes=declared_changes,
            prev_hash=prev_hash,
        )
        return IntentChain(
            origin_intent=self.origin_intent,
            scope_deltas=self.scope_deltas + [delta],
            schema_version=self.schema_version,
        )

    def effective_scope(self) -> Dict[str, Any]:
        """Origin scope merged with every declared delta in order."""
        scope: Dict[str, Any] = dict(self.origin_intent.scope)
        for delta in self.scope_deltas:
            scope.update(delta.declared_changes)
        return scope

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "origin_intent": self.origin_intent.to_dict(),
            "scope_deltas": [d.to_dict() for d in self.scope_deltas],
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "IntentChain":
        try:
            return cls(
                origin_intent=OriginIntent.from_dict(d["origin_intent"]),
                scope_deltas=[ScopeDelta.from_dict(s) for s in d.get("scope_deltas", [])],
                schema_version=d.get("schema_version", "pact-a2a/1.0"),
            )
        except KeyError as exc:
            raise ValueError(f"IntentChain.from_dict: missing required field {exc}") from exc
