"""The gate must fail closed. Every test here is a way it used to be possible
to publish something wrong."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from pipeline import gate, manifest as mf
from pipeline.adapters import studio as studio_adapter
from tests.conftest import EPISODE_ID


def ready(episode: dict, studio_project: Path) -> dict:
    studio_adapter.produce(episode, root=studio_project)
    studio_adapter.accept_facts(episode, reviewer="operator")
    return episode


def failures(report: dict) -> set[str]:
    return {c["id"] for c in report["blocking"]}


@pytest.fixture
def valid(episode, studio_project, topic_sheet) -> dict:
    return ready(episode, studio_project)


def test_clean_episode_passes(valid):
    report = gate.check(valid)
    assert report["ok"], failures(report)


def test_facts_must_be_accepted_before_approval(episode, studio_project, topic_sheet):
    studio_adapter.produce(episode, root=studio_project)
    report = gate.check(episode, require_facts=True)
    assert not report["ok"]
    assert "facts" in failures(report)
    # ...but a freshly rendered episode is allowed to proceed to fact review.
    assert gate.check(episode, require_facts=False)["ok"]


def test_hash_mismatch_blocks(valid):
    video = mf.artifact_path(valid, "video")
    Path(video).write_bytes(Path(video).read_bytes() + b"\x00")
    report = gate.check(valid)
    assert "artifact:video" in failures(report)
    assert "SHA-256 mismatch" in next(
        c["detail"] for c in report["blocking"] if c["id"] == "artifact:video"
    )


def test_missing_artifact_blocks(valid):
    mf.artifact_path(valid, "metadata").unlink()
    assert "artifact:metadata" in failures(gate.check(valid))


def test_zero_byte_artifact_blocks(valid):
    path = mf.artifact_path(valid, "script")
    path.write_bytes(b"")
    assert "artifact:script" in failures(gate.check(valid))


def test_wrong_resolution_blocks(episode, studio_project, topic_sheet):
    from tests.conftest import make_video

    video = studio_project / "projects" / "test-episode" / "final_1080x1920.mp4"
    make_video(video, size="720x1280")
    studio_adapter.produce(episode, root=studio_project)
    studio_adapter.accept_facts(episode, reviewer="operator")
    report = gate.check(episode)
    assert "media" in failures(report)


def test_missing_audio_blocks(episode, studio_project, topic_sheet):
    from tests.conftest import make_video

    video = studio_project / "projects" / "test-episode" / "final_1080x1920.mp4"
    make_video(video, with_audio=False)
    studio_adapter.produce(episode, root=studio_project)
    studio_adapter.accept_facts(episode, reviewer="operator")
    report = gate.check(episode)
    detail = next(c["detail"] for c in report["blocking"] if c["id"] == "media")
    assert "no audio stream" in detail


def test_qc_not_pass_blocks(valid):
    qc = mf.artifact_path(valid, "qc")
    data = json.loads(qc.read_text())
    data["status"] = "blocked"
    data["issues"] = ["captions.json missing"]
    qc.write_text(json.dumps(data))
    mf.stamp_artifact(valid, "qc", qc)
    report = gate.check(valid)
    assert "qc" in failures(report)


def test_no_sources_blocks(valid):
    valid["sources"] = []
    report = gate.check(valid)
    assert "sources" in failures(report)


def test_source_missing_from_sheet_blocks(valid):
    valid["sources"] = ["https://example.com/invented"]
    report = gate.check(valid)
    assert "sources:sheet" in failures(report)


def test_empty_title_blocks(valid):
    meta = mf.artifact_path(valid, "metadata")
    data = json.loads(meta.read_text())
    data["youtube"]["title"] = ""
    meta.write_text(json.dumps(data))
    mf.stamp_artifact(valid, "metadata", meta)
    assert "metadata:title" in failures(gate.check(valid))


def test_overlong_title_blocks(valid):
    meta = mf.artifact_path(valid, "metadata")
    data = json.loads(meta.read_text())
    data["youtube"]["title"] = "x" * 101
    meta.write_text(json.dumps(data))
    mf.stamp_artifact(valid, "metadata", meta)
    assert "metadata:title" in failures(gate.check(valid))


def test_long_title_warns_but_passes(valid):
    meta = mf.artifact_path(valid, "metadata")
    data = json.loads(meta.read_text())
    data["youtube"]["title"] = "x" * 85
    meta.write_text(json.dumps(data))
    mf.stamp_artifact(valid, "metadata", meta)
    report = gate.check(valid)
    assert report["ok"]
    assert "metadata:title" in {c["id"] for c in report["warnings"]}


def test_banned_phrasing_blocks(valid):
    valid["banned_phrases"] = ["44.9% of people"]
    valid["required_phrases"] = ["383 medical students"]
    meta = mf.artifact_path(valid, "metadata")
    data = json.loads(meta.read_text())
    data["youtube"]["description"] = "44.9% of people feel this."
    meta.write_text(json.dumps(data))
    mf.stamp_artifact(valid, "metadata", meta)
    report = gate.check(valid)
    assert "metadata:banned" in failures(report)
    assert "metadata:required" in failures(report)


def test_missing_tag_blocks(valid):
    meta = mf.artifact_path(valid, "metadata")
    data = json.loads(meta.read_text())
    data["youtube"]["tags"] = []
    meta.write_text(json.dumps(data))
    mf.stamp_artifact(valid, "metadata", meta)
    assert "metadata:tags" in failures(gate.check(valid))


def test_approve_refuses_a_plain_yes(valid):
    from pipeline.core import PipelineError

    for phrase in ("yes", "ok", "approve", "APPROVE", "sure"):
        with pytest.raises(PipelineError, match="not a recognised approval phrase"):
            gate.approve(valid, phrase=phrase, platform="youtube", reviewer="op")


def test_approve_refuses_when_gate_blocks(valid):
    from pipeline.core import GateBlocked

    valid["sources"] = []
    with pytest.raises(GateBlocked):
        gate.approve(valid, phrase="APPROVE YOUTUBE PRIVATE",
                     platform="youtube", reviewer="op")


def test_approve_instagram_is_locked_on_first_run(valid):
    from pipeline.core import PipelineError

    with pytest.raises(PipelineError, match="Instagram is locked"):
        gate.approve(valid, phrase="APPROVE INSTAGRAM",
                     platform="instagram", reviewer="op")


def test_approve_works_once_reviewed(valid):
    result = gate.approve(valid, phrase="APPROVE YOUTUBE PRIVATE",
                          platform="youtube", reviewer="operator")
    assert result["approval"]["content_sha256"] == mf.video_sha(valid)
    assert mf.approval_valid(valid, "youtube")[0]


def test_sheet_source_matching_ignores_scheme_and_trailing_slash(topic_sheet):
    from pipeline import sheet

    assert sheet.source_in_sheet(EPISODE_ID, "http://www.pubmed.ncbi.nlm.nih.gov/36445195")
    assert not sheet.source_in_sheet(EPISODE_ID, "https://pubmed.ncbi.nlm.nih.gov/00000000/")


def test_instagram_approval_needs_its_own_metadata(valid):
    from pipeline.core import GateBlocked, load_json

    valid["publishes"]["youtube"] = {"video_id": "prev"}  # unlock IG

    meta = mf.artifact_path(valid, "metadata")
    data = json.loads(meta.read_text())
    data.pop("instagram")
    meta.write_text(json.dumps(data))
    mf.stamp_artifact(valid, "metadata", meta)

    with pytest.raises(GateBlocked) as exc:
        gate.approve(valid, phrase="APPROVE INSTAGRAM",
                     platform="instagram", reviewer="op")
    ids = {c["id"] for c in exc.value.failures()}
    assert {"instagram:caption", "instagram:cover"} <= ids


def test_instagram_thumb_offset_outside_the_video_blocks(valid):
    from pipeline.core import GateBlocked

    valid["publishes"]["youtube"] = {"video_id": "prev"}
    meta = mf.artifact_path(valid, "metadata")
    data = json.loads(meta.read_text())
    data["instagram"]["thumbOffsetMs"] = 999_000
    meta.write_text(json.dumps(data))
    mf.stamp_artifact(valid, "metadata", meta)

    with pytest.raises(GateBlocked) as exc:
        gate.approve(valid, phrase="APPROVE INSTAGRAM",
                     platform="instagram", reviewer="op")
    assert "instagram:cover" in {c["id"] for c in exc.value.failures()}


def test_instagram_approval_passes_with_a_valid_sidecar(valid):
    valid["publishes"]["youtube"] = {"video_id": "prev"}
    result = gate.approve(valid, phrase="APPROVE INSTAGRAM",
                          platform="instagram", reviewer="op")
    assert result["approval"]["platform"] == "instagram"
