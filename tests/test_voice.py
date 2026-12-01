"""The voice gate.

``AutoMake/docs/voice_release_decision.md`` says Edge-TTS is
``approved_for_publish: false``. A licence fact has to be a blocking check, not
a note in a doc, so these tests pin it down.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from pipeline import gate, voice
from pipeline.adapters import studio as studio_adapter
from tests.conftest import EPISODE_ID


def _write(project: Path, **record) -> Path:
    path = project / "data" / "voice_generation_log.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record))
    return path


def test_kokoro_is_allowed():
    report = voice.assess({"engine": "kokoro", "voice": "am_michael",
                           "license": "apache-2.0"})
    assert report["ok"], report["blocking"]


def test_edge_tts_is_blocked():
    report = voice.assess({"engine": "edge-tts", "voice": "en-US-JennyNeural",
                           "license": "under_review"})
    assert not report["ok"]
    joined = " ".join(report["blocking"])
    assert "blocked by brand/voice_policy.json" in joined


def test_neural_voice_pattern_is_blocked_even_under_an_allowed_engine():
    report = voice.assess({"engine": "kokoro", "voice": "en-US-JennyNeural",
                           "license": "apache-2.0"})
    assert not report["ok"]
    assert any("jenny" in b.lower() for b in report["blocking"])


def test_unknown_engine_fails_closed():
    report = voice.assess({"engine": "some-new-tts", "voice": "x",
                           "license": "apache-2.0"})
    assert not report["ok"]
    assert any("not on the approved list" in b for b in report["blocking"])


def test_missing_record_fails_closed():
    report = voice.assess(None)
    assert not report["ok"]
    assert "no voice record" in report["blocking"][0]


def test_missing_licence_warns_but_does_not_block():
    report = voice.assess({"engine": "fish", "voice": "am_michael"})
    assert report["ok"]
    assert report["warnings"]


def test_reads_the_studio_log_before_the_script(tmp_path):
    project = tmp_path / "project"
    _write(project, engine="kokoro", voice="am_michael", license="apache-2.0")
    (project / "script.json").write_text(json.dumps({"tts_provider": "fish"}))
    record = voice.read(project)
    assert record["engine"] == "kokoro"
    assert record["source"].endswith("voice_generation_log.json")


def test_falls_back_to_script_json(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "script.json").write_text(json.dumps(
        {"tts_provider": "fish", "voice": "am_michael"}))
    record = voice.read(project)
    assert record["engine"] == "fish"
    assert "script.json" in record["note"]


def test_gate_blocks_an_edge_tts_render(episode, studio_project, topic_sheet):
    project = studio_project / "projects" / "test-episode"
    _write(project, engine="edge-tts", voice="en-US-JennyNeural",
           license="under_review")
    studio_adapter.produce(episode, root=studio_project)
    studio_adapter.accept_facts(episode, reviewer="operator")

    report = gate.check(episode)
    assert "voice" in {c["id"] for c in report["blocking"]}
    assert not episode["gates"]["voice"]["passed"]


def test_gate_blocks_a_swapped_narration(episode, studio_project, topic_sheet):
    project = studio_project / "projects" / "test-episode"
    studio_adapter.produce(episode, root=studio_project)
    studio_adapter.accept_facts(episode, reviewer="operator")
    assert gate.check(episode)["ok"]

    _write(project, engine="kokoro", voice="af_bella", license="apache-2.0")
    report = gate.check(episode)
    assert "voice" in {c["id"] for c in report["blocking"]}
    assert "changed since the render was stamped" in next(
        c["detail"] for c in report["blocking"] if c["id"] == "voice"
    )


def test_gate_blocks_when_the_manifest_has_no_studio_link(episode, topic_sheet):
    episode["studio"]["project"] = None
    report = gate.check(episode)
    assert "voice" in {c["id"] for c in report["blocking"]}
