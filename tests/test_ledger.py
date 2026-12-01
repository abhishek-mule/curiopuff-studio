"""Ledger: append-only, idempotent, and never silently rewritten."""
from __future__ import annotations

import json

import pytest

from pipeline import ledger
from pipeline.core import PipelineError


def test_append_and_read(ledger_path):
    ledger.append({"event": "rendered", "episode_id": "ep1",
                   "idempotency_key": "ep1:rendered:abc"}, ledger_path)
    events = ledger.read(ledger_path)
    assert len(events) == 1
    assert events[0]["event"] == "rendered"
    assert events[0]["ts"]


def test_key_is_stable_and_content_bound():
    a = ledger.idempotency_key("ep1", "youtube_publish", "youtube", "deadbeef" * 8)
    b = ledger.idempotency_key("ep1", "youtube_publish", "youtube", "deadbeef" * 8)
    c = ledger.idempotency_key("ep1", "youtube_publish", "youtube", "cafebabe" * 8)
    assert a == b
    assert a != c


def test_commit_refuses_a_repeated_side_effect(ledger_path):
    event = {"event": "youtube_publish", "episode_id": "ep1",
             "idempotency_key": "ep1:youtube_publish:youtube:abc"}
    ledger.commit(event, path=ledger_path)
    with pytest.raises(PipelineError, match="already recorded"):
        ledger.commit(event, path=ledger_path)
    assert len(ledger.read(ledger_path)) == 1


def test_commit_requires_a_key(ledger_path):
    with pytest.raises(PipelineError):
        ledger.commit({"event": "x", "episode_id": "ep1"}, path=ledger_path)


def test_corrupt_line_is_reported_not_ignored(ledger_path):
    ledger_path.write_text('{"event": "ok"}\nnot json\n')
    with pytest.raises(PipelineError, match="corrupt"):
        ledger.read(ledger_path)


def test_verify_chain_flags_missing_fields(ledger_path):
    ledger.append({"event": "", "episode_id": "", "idempotency_key": ""}, ledger_path)
    problems = ledger.verify_chain(path=ledger_path)
    assert len(problems) == 3


def test_legacy_import_is_idempotent(tmp_path, ledger_path):
    source = tmp_path / "publish_audit.jsonl"
    source.write_text(json.dumps({
        "timestamp": "2026-11-22T11:41:25Z",
        "project": "projects/2026-11-21_brain-embarrassment",
        "platform": "youtube",
        "action": "privacy_change_dry_run",
        "file_sha256": "aa" * 32,
    }) + "\n")
    assert ledger.import_legacy(source, path=ledger_path) == 1
    assert ledger.import_legacy(source, path=ledger_path) == 0
    assert source.exists()
