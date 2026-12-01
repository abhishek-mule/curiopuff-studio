"""End to end through the CLI: init -> produce -> facts -> review -> approve.

The publish half asserts the two things that matter most: a dry run makes no
network calls, and a real publish cannot happen twice for the same bytes.
"""
from __future__ import annotations

import json

import pytest

from pipeline import cli, ledger, manifest as mf
from pipeline.adapters import youtube as yt_adapter
from tests.conftest import E2E_ID


@pytest.fixture(autouse=True)
def fresh_episode(monkeypatch):
    """Every test in this module starts with a clean episode and ledger."""
    import shutil

    from pipeline import core

    episode_dir = core.EPISODES_DIR / E2E_ID
    shutil.rmtree(episode_dir, ignore_errors=True)
    for path in (core.STATE_DIR / "ledger.jsonl",):
        path.unlink(missing_ok=True)
    yield


@pytest.fixture
def studio_env(monkeypatch, studio_project, topic_sheet):
    monkeypatch.setenv("CURIOPUFF_STUDIO", str(studio_project))
    monkeypatch.setattr(ledger, "LEDGER_PATH", studio_project.parent / "ledger.jsonl")
    return studio_project


def run(*argv: str) -> int:
    return cli.main(list(argv))


def test_no_network_is_touched_by_init_or_produce(studio_env, monkeypatch):
    def explode(*_a, **_k):
        raise AssertionError("network or SDK touched during an offline command")

    monkeypatch.setattr(yt_adapter, "client", explode)

    assert run("init", E2E_ID, "--project", "projects/test-episode") == 0
    assert run("produce", E2E_ID) == 0
    doc = mf.load(E2E_ID)
    assert doc["state"] == "validated"


def test_approve_before_facts_is_refused(studio_env):
    run("init", E2E_ID, "--project", "projects/test-episode")
    run("produce", E2E_ID)
    assert run("approve", E2E_ID, "--phrase", "APPROVE YOUTUBE PRIVATE") != 0
    assert mf.load(E2E_ID)["approvals"]["youtube"] is None


def test_plain_yes_is_never_an_approval(studio_env):
    run("init", E2E_ID, "--project", "projects/test-episode")
    run("produce", E2E_ID)
    run("facts", E2E_ID, "--accept")
    for phrase in ("yes", "ok", "looks good"):
        assert run("approve", E2E_ID, "--phrase", phrase) != 0
    assert mf.load(E2E_ID)["state"] == "review_ready"


def test_full_flow_to_private_youtube_publish(studio_env, monkeypatch):
    assert run("init", E2E_ID, "--project", "projects/test-episode") == 0
    assert run("produce", E2E_ID) == 0
    assert run("facts", E2E_ID, "--accept") == 0
    assert run("review", E2E_ID) == 0
    assert mf.load(E2E_ID)["state"] == "review_ready"

    # Dry run: needs a passing gate, not an approval, and no network.
    def explode(*_a, **_k):
        raise AssertionError("dry run touched the network")

    monkeypatch.setattr(yt_adapter, "client", explode)
    assert run("publish", E2E_ID, "--platform", "youtube", "--dry-run") == 0
    doc = mf.load(E2E_ID)
    assert doc["state"] == "review_ready"
    assert not [e for e in ledger.read(ledger.LEDGER_PATH)
                if e["event"] == "youtube_publish"]

    assert run("approve", E2E_ID, "--phrase", "APPROVE YOUTUBE PRIVATE") == 0
    assert mf.load(E2E_ID)["state"] == "approved"

    calls = []

    def fake_publish(manifest_doc, *, dry_run_only=False):
        calls.append(manifest_doc["episode_id"])
        return {
            "platform": "youtube",
            "video_id": "abc123",
            "studio_url": "https://studio.youtube.com/video/abc123/edit",
            "privacy": "private",
            "state": "private",
            "at": "2026-12-01T00:00:00+00:00",
            "content_sha256": manifest_doc["artifacts"]["video"]["sha256"],
        }

    monkeypatch.setattr(yt_adapter, "publish", fake_publish)
    assert run("publish", E2E_ID, "--platform", "youtube", "--confirm", "PUBLISH") == 0
    assert calls == [E2E_ID]

    doc = mf.load(E2E_ID)
    assert doc["publishes"]["youtube"]["video_id"] == "abc123"
    assert doc["publishes"]["youtube"]["privacy"] == "private"
    assert doc["state"] == "published"

    events = ledger.read(ledger.LEDGER_PATH)
    kinds = [e["event"] for e in events]
    assert "approval" in kinds and "youtube_publish" in kinds

    # The same bytes must never upload twice.
    assert run("publish", E2E_ID, "--platform", "youtube",
               "--confirm", "PUBLISH") != 0
    assert calls == [E2E_ID]


def test_publish_requires_the_typed_word(studio_env, monkeypatch):
    run("init", E2E_ID, "--project", "projects/test-episode")
    run("produce", E2E_ID)
    run("facts", E2E_ID, "--accept")
    run("review", E2E_ID)
    run("approve", E2E_ID, "--phrase", "APPROVE YOUTUBE PRIVATE")

    called = []
    monkeypatch.setattr(yt_adapter, "publish",
                        lambda *a, **k: called.append(1) or {})
    assert run("publish", E2E_ID, "--platform", "youtube", "--confirm", "yes") != 0
    assert called == []


def test_instagram_is_locked_until_youtube_published(studio_env):
    run("init", E2E_ID, "--project", "projects/test-episode")
    run("produce", E2E_ID)
    run("facts", E2E_ID, "--accept")
    run("review", E2E_ID)
    assert run("approve", E2E_ID, "--phrase", "APPROVE INSTAGRAM") != 0


def test_revise_voids_the_approval(studio_env):
    run("init", E2E_ID, "--project", "projects/test-episode")
    run("produce", E2E_ID)
    run("facts", E2E_ID, "--accept")
    run("review", E2E_ID)
    run("approve", E2E_ID, "--phrase", "APPROVE YOUTUBE PRIVATE")

    assert run("reject", E2E_ID, "--phrase", "REVISE",
               "--reason", "number needs the sample qualifier") == 0
    doc = mf.load(E2E_ID)
    assert doc["approvals"]["youtube"] is None
    assert mf.approval_valid(doc, "youtube")[0] is False


def test_ledger_and_status_run(studio_env):
    run("init", E2E_ID, "--project", "projects/test-episode")
    run("produce", E2E_ID)
    assert run("status") == 0
    assert run("status", E2E_ID) == 0
    assert run("ledger", "--episode", E2E_ID) == 0
    assert run("ledger", "--episode", E2E_ID, "--json") == 0


def test_dry_run_produce_changes_nothing(studio_env):
    run("init", E2E_ID, "--project", "projects/test-episode")
    before = mf.load(E2E_ID)
    assert run("produce", E2E_ID, "--dry-run") == 0
    after = mf.load(E2E_ID)
    assert after["state"] == before["state"] == "planned"
    assert after["history"] == before["history"]
    assert after["updated_at"] == before["updated_at"]
