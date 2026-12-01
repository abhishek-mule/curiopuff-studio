"""The manifest binds approvals to bytes. That binding is the product."""
from __future__ import annotations

import json

import pytest

from pipeline import manifest as mf
from pipeline.core import PipelineError


def _manifest_with_video(tmp_path, payload: bytes = b"video-bytes"):
    video = tmp_path / "final.mp4"
    video.write_bytes(payload)
    doc = mf.new("ep_test", topic="t", working_title="w", sources=["https://x.test/a"])
    mf.stamp_artifact(doc, "video", video)
    return doc, video


def test_approval_is_bound_to_the_current_hash(tmp_path):
    doc, video = _manifest_with_video(tmp_path)
    record = mf.record_approval(doc, phrase="APPROVE YOUTUBE PRIVATE",
                                platform="youtube", reviewer="operator")
    assert record["content_sha256"] == mf.video_sha(doc)
    ok, _ = mf.approval_valid(doc, "youtube")
    assert ok

    # One byte changes -> the approval is void, with no code path to keep it.
    video.write_bytes(b"video-bytez")
    mf.stamp_artifact(doc, "video", video)
    ok, detail = mf.approval_valid(doc, "youtube")
    assert not ok
    assert "void" in detail


def test_phrase_must_authorise_the_platform(tmp_path):
    doc, _ = _manifest_with_video(tmp_path)
    with pytest.raises(PipelineError, match="does not authorise"):
        mf.record_approval(doc, phrase="APPROVE INSTAGRAM",
                           platform="youtube", reviewer="operator")


def test_approve_both_covers_both_platforms(tmp_path):
    doc, _ = _manifest_with_video(tmp_path)
    mf.record_approval(doc, phrase="APPROVE BOTH", platform="youtube", reviewer="op")
    mf.record_approval(doc, phrase="APPROVE BOTH", platform="instagram", reviewer="op")
    assert mf.approval_valid(doc, "youtube")[0]
    assert mf.approval_valid(doc, "instagram")[0]


def test_repeating_the_same_approval_is_refused(tmp_path):
    doc, _ = _manifest_with_video(tmp_path)
    mf.record_approval(doc, phrase="APPROVE YOUTUBE PRIVATE",
                       platform="youtube", reviewer="op")
    with pytest.raises(PipelineError, match="already approved"):
        mf.record_approval(doc, phrase="APPROVE YOUTUBE PRIVATE",
                           platform="youtube", reviewer="op")


def test_metadata_change_voids_the_approval(tmp_path):
    doc, _ = _manifest_with_video(tmp_path)
    meta = tmp_path / "metadata.json"
    meta.write_text(json.dumps({"title": "one"}))
    mf.stamp_artifact(doc, "metadata", meta)
    mf.record_approval(doc, phrase="APPROVE YOUTUBE PRIVATE",
                       platform="youtube", reviewer="op")
    meta.write_text(json.dumps({"title": "two"}))
    mf.stamp_artifact(doc, "metadata", meta)
    ok, detail = mf.approval_valid(doc, "youtube")
    assert not ok
    assert "metadata" in detail


def test_clear_approvals_voids_everything(tmp_path):
    doc, _ = _manifest_with_video(tmp_path)
    mf.record_approval(doc, phrase="APPROVE BOTH", platform="youtube", reviewer="op")
    mf.record_approval(doc, phrase="APPROVE BOTH", platform="instagram", reviewer="op")
    mf.clear_approvals(doc, reason="REVISE: wrong number")
    assert doc["approvals"] == {"youtube": None, "instagram": None}
    assert not mf.gate_passed(doc, "human_review")


def test_state_projection_is_read_only(tmp_path, monkeypatch):
    monkeypatch.setattr(mf, "EPISODES_DIR", tmp_path)
    doc, _ = _manifest_with_video(tmp_path)
    doc["episode_id"] = "ep_proj"
    (tmp_path / "ep_proj").mkdir()
    mf.save(doc)
    projection = json.loads((tmp_path / "ep_proj" / "state.json").read_text())
    assert projection["status"] == doc["state"]
    assert projection["_generated_by"].startswith("pipeline/")


def test_unknown_state_is_rejected_on_load(tmp_path, monkeypatch):
    monkeypatch.setattr(mf, "EPISODES_DIR", tmp_path)
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "episode.json").write_text(json.dumps({
        "schema": mf.SCHEMA, "episode_id": "bad", "state": "totally_made_up",
    }))
    with pytest.raises(PipelineError, match="unknown state"):
        mf.load("bad")
