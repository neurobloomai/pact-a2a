"""
pact_a2a/adapter.py

Thin glue between IntentChain and two surfaces:

  A2A Task dict  — attach() / extract() operate on Task.metadata["pact_a2a"]
  pact-ax-client — handoff_state() / unwrap_task() wrap/unwrap state_data so
                   Agent.handoff(to_agent, state_data=handoff_state(task)) works
                   without any changes to pact-ax-client internals.

The adapter does not own transport or trust scoring — pact-ax-client does that.
"""

from __future__ import annotations

from typing import Any, Dict

from .primitives import IntentChain
from .verify import FidelityError

PACT_A2A_KEY = "pact_a2a"

# Declare extension URI in AgentCard.capabilities.extensions[] so receivers
# know to expect the metadata block before reading it.
EXTENSION_URI = "https://pact-a2a.neurobloom.ai/v1"


def attach(task: Dict[str, Any], chain: IntentChain) -> Dict[str, Any]:
    """
    Attach an IntentChain to an A2A task's metadata block.

    Returns a shallow copy of task — does not mutate the input.

    Raises
    ------
    FidelityError
        If the task already carries a pact_a2a envelope. origin_intent is
        issued once at origin and never reconstructed — re-attachment is
        reconstruction wearing a different costume.
    """
    task = dict(task)
    task["metadata"] = dict(task.get("metadata") or {})
    if PACT_A2A_KEY in task["metadata"]:
        raise FidelityError(
            f"Task '{task.get('id', '?')}' already carries a pact_a2a envelope — "
            "origin_intent is attached once at origin and never reconstructed."
        )
    task["metadata"][PACT_A2A_KEY] = chain.to_dict()
    return task


def extract(task: Dict[str, Any]) -> IntentChain:
    """
    Extract the IntentChain from a task's metadata block.

    Raises ValueError if the block is absent — callers should treat that
    as a fidelity failure (the chain was dropped in transit).
    """
    metadata = task.get("metadata") or {}
    block = metadata.get(PACT_A2A_KEY)
    if block is None:
        raise ValueError(
            f"Task '{task.get('id', '?')}' has no metadata['{PACT_A2A_KEY}'] block — "
            "chain may have been stripped in transit"
        )
    return IntentChain.from_dict(block)


def handoff_state(task: Dict[str, Any]) -> Dict[str, Any]:
    """
    Wrap a pact_a2a-annotated A2A task as state_data for pact-ax-client.

    Usage:
        result = agent.handoff(to_agent, state_data=handoff_state(task))
    """
    return {"a2a_task": task}


def unwrap_task(state_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Inverse of handoff_state — recover the A2A task from received state_data.

    Raises ValueError if the key is absent.
    """
    task = state_data.get("a2a_task")
    if task is None:
        raise ValueError("state_data has no 'a2a_task' key")
    return task
