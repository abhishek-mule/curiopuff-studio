"""State machine: only forward edges, and blocks must explain themselves."""
from __future__ import annotations

import pytest

from pipeline import states
from pipeline.core import PipelineError


def test_happy_path_is_linear():
    doc = {"state": states.PLANNED, "history": []}
    for target in (states.BRIEFED, states.RENDERING, states.RENDERED,
                   states.VALIDATED, states.REVIEW_READY,
                   states.APPROVED, states.PUBLISHED):
        states.transition(doc, target, reason="test")
        assert doc["state"] == target
    assert [e["to"] for e in doc["history"]] == [
        states.BRIEFED, states.RENDERING, states.RENDERED, states.VALIDATED,
        states.REVIEW_READY, states.APPROVED, states.PUBLISHED,
    ]


def test_skipping_render_is_illegal():
    doc = {"state": states.BRIEFED, "history": []}
    with pytest.raises(states.IllegalTransition):
        states.transition(doc, states.APPROVED)
    assert doc["state"] == states.BRIEFED


def test_published_is_terminal():
    doc = {"state": states.PUBLISHED, "history": []}
    for target in (states.BRIEFED, states.APPROVED, states.BLOCKED):
        with pytest.raises(states.IllegalTransition):
            states.transition(doc, target)


def test_block_requires_a_reason():
    doc = {"state": states.VALIDATED, "history": []}
    with pytest.raises(PipelineError):
        states.transition(doc, states.BLOCKED)
    states.transition(doc, states.BLOCKED, reason="hash mismatch")
    assert doc["state"] == states.BLOCKED
    assert doc["resume_state"] == states.VALIDATED


def test_blocked_resumes_only_to_declared_states():
    doc = {"state": states.BLOCKED, "resume_state": states.RENDERED, "history": []}
    with pytest.raises(states.IllegalTransition):
        states.transition(doc, states.PUBLISHED)
    states.transition(doc, states.RENDERED, reason="operator retry")
    assert doc["state"] == states.RENDERED
    assert doc["resume_state"] is None


def test_same_state_is_a_noop():
    doc = {"state": states.RENDERED, "history": []}
    states.transition(doc, states.RENDERED)
    assert doc["history"] == []
