"""The episode state machine.

Only declared edges are legal. Anything else raises, so a typo or a shortcut
in a command cannot silently move an episode towards publishing.

    planned ──brief──► briefed ──render──► rendering ──► rendered
                                                          │
                                                    validate
                                                          ▼
                                                      validated
                                                          │
                                                       review
                                                          ▼
                                                    review_ready
                                                          │ approve
                                                          ▼
                                                      approved
                                                          │ publish
                                                          ▼
                                                      published

``blocked`` and ``failed`` are reachable from any non-terminal state and carry
a reason plus the state they can resume to.
"""
from __future__ import annotations

from .core import PipelineError, now_iso

PLANNED = "planned"
BRIEFED = "briefed"
RENDERING = "rendering"
RENDERED = "rendered"
VALIDATED = "validated"
REVIEW_READY = "review_ready"
APPROVED = "approved"
PUBLISHED = "published"
BLOCKED = "blocked"
FAILED = "failed"

TERMINAL = frozenset({PUBLISHED})

ALL_STATES = (
    PLANNED, BRIEFED, RENDERING, RENDERED,
    VALIDATED, REVIEW_READY, APPROVED,
    PUBLISHED, BLOCKED, FAILED,
)

#: Forward-only edges. An episode can only ever move down this graph.
#:
#: ``briefed -> rendered`` is the *ingest* edge: an externally rendered
#: package (Arena -> Drive) arrives complete, so there is no local
#: ``rendering`` step to record. It is one edge, not a shortcut around the
#: gate: ``rendered`` still has to earn ``validated``.
TRANSITIONS: dict[str, frozenset[str]] = {
    PLANNED:      frozenset({BRIEFED}),
    BRIEFED:      frozenset({RENDERING, RENDERED}),
    RENDERING:    frozenset({RENDERED}),
    RENDERED:     frozenset({VALIDATED}),
    VALIDATED:    frozenset({REVIEW_READY}),
    REVIEW_READY: frozenset({APPROVED}),
    APPROVED:     frozenset({PUBLISHED}),
    PUBLISHED:    frozenset(),
    BLOCKED:      frozenset(),
    FAILED:       frozenset(),
}

#: States a blocked/failed episode may resume into. Deliberately explicit —
#: recovery is a decision, not a wildcard.
RESUMABLE = frozenset({BRIEFED, RENDERING, RENDERED, VALIDATED, REVIEW_READY, APPROVED})

#: States an episode must be in before it may publish.
PUBLISHABLE = frozenset({APPROVED, PUBLISHED})


class IllegalTransition(PipelineError):
    """Attempted to move an episode along an edge that does not exist."""

    def __init__(self, current: str, target: str):
        legal = sorted(TRANSITIONS.get(current, frozenset()))
        super().__init__(
            f"Illegal state transition: {current!r} -> {target!r}. "
            f"Legal next states from {current!r}: {', '.join(legal) or 'none'}.",
            hint="Run `python -m pipeline status` to see where this episode actually is.",
        )
        self.current = current
        self.target = target


def can_transition(current: str, target: str) -> bool:
    if current == target:
        return False
    if current == PUBLISHED:
        return False
    if target in (BLOCKED, FAILED):
        return True
    if current in (BLOCKED, FAILED):
        return target in RESUMABLE
    return target in TRANSITIONS.get(current, frozenset())


def assert_transition(current: str, target: str) -> None:
    if current not in ALL_STATES:
        raise PipelineError(f"Unknown state {current!r} in manifest.")
    if current == target:
        return
    if not can_transition(current, target):
        raise IllegalTransition(current, target)


def transition(manifest: dict, target: str, *, reason: str = "") -> dict:
    """Move a manifest to ``target`` and append an immutable history entry.

    Mutates and returns the manifest. Caller persists it.
    """
    current = manifest.get("state") or PLANNED
    assert_transition(current, target)
    if current == target:
        return manifest

    entry: dict = {"at": now_iso(), "from": current, "to": target}
    if reason:
        entry["reason"] = reason

    if target in (BLOCKED, FAILED):
        if not reason:
            raise PipelineError(
                f"Moving to {target!r} requires a reason — a block with no "
                "explanation is not actionable."
            )
        manifest["resume_state"] = current if current not in (BLOCKED, FAILED) else manifest.get("resume_state")
    elif current in (BLOCKED, FAILED):
        manifest["resume_state"] = None

    manifest["state"] = target
    manifest.setdefault("history", []).append(entry)
    return manifest


def describe() -> str:
    """Human-readable diagram of the legal graph, for `pipeline status`."""
    lines = []
    ordered = [
        (PLANNED, BRIEFED), (BRIEFED, RENDERING), (RENDERING, RENDERED),
        (RENDERED, VALIDATED), (VALIDATED, REVIEW_READY),
        (REVIEW_READY, APPROVED), (APPROVED, PUBLISHED),
    ]
    lines.append("  " + " -> ".join(s for s, _ in ordered) + f" -> {PUBLISHED}")
    lines.append("  any state -> blocked | failed (with reason), resume to: "
                 + ", ".join(sorted(RESUMABLE)))
    return "\n".join(lines)
