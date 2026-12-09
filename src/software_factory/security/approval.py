"""Human approval parsing.

Only the exact words ``approve`` and ``reject`` count. An empty response, a
timeout, or any other text is not approval and must not be recorded as one.
The ``factory approve`` and ``factory reject`` commands are themselves explicit
decisions; they do not go through this parser.
"""

from __future__ import annotations

from typing import Literal

from software_factory.exceptions import PermissionDenied
from software_factory.util import utcnow

ApprovalWord = Literal["approved", "rejected", "missing", "ambiguous"]


def interpret_approval_response(text: str | None) -> ApprovalWord:
    if text is None:
        return "missing"
    stripped = text.strip().lower()
    if stripped == "approve":
        return "approved"
    if stripped == "reject":
        return "rejected"
    return "ambiguous"


def human_decision(state: dict, kind: str) -> bool | None:
    """Return True, False, or None for the latest explicit decision of ``kind``.

    Values other than ``approved`` and ``rejected`` are ignored. None means the
    human has not decided.
    """

    matches = [item for item in state.get("approvals") or [] if item.get("kind") == kind]
    if not matches:
        return None
    decision = matches[-1].get("decision")
    if decision == "approved":
        return True
    if decision == "rejected":
        return False
    return None


def record_human_decision(state: dict, decision: str, comment: str = "") -> dict:
    if decision not in {"approved", "rejected"}:
        raise PermissionDenied(
            "Only an explicit 'approved' or 'rejected' decision can be recorded. "
            "Missing and ambiguous responses are not approval."
        )
    pending = state.get("pending_approval")
    if not pending:
        raise PermissionDenied("There is no pending approval for this task.")
    approvals = list(state.get("approvals") or [])
    approvals.append(
        {
            "kind": pending["kind"],
            "decision": decision,
            "comment": comment,
            "at": utcnow(),
            "path": pending.get("path"),
        }
    )
    state["approvals"] = approvals
    return state
