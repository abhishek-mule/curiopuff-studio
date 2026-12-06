"""Arena package tool writes the return manifest only after validation."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from pipeline import ingest
from pipeline.core import PipelineError, sha256_file
from scripts.package_arena_return import package
from tests.conftest import make_video


EPISODE_ID = "zz_arena_package"


def _write_package(folder: Path) -> tuple[Path, str, str]:
    folder.mkdir(parents=True)
    names = {role: values[0].format(episode_id=EPISODE_ID)
             for role, values in ingest.ROLE_PATTERNS.items()
             if role != "return_manifest"}
    narration_sha = "a" * 64
    video = make_video(folder / names["video"])
    video_sha = sha256_file(video)
    data = {
        "cover": b"jpeg bytes",
        "sidecar": b"{}",
        "timeline": b"{}",
        "narration": json.dumps({"engine": "gemini", "voice": "Puck",
                                 "license": "google-gemini-api-terms",
                                 "audio_sha256": narration_sha}).encode(),
        "assets": b"{}",
        "clearance": b"{}",
        "master_audio": b"audio bytes",
        "render_report": json.dumps({
            "schema": ingest.RENDER_REPORT_SCHEMA,
            "episode_id": EPISODE_ID,
            "status": "PASS",
            "input_audio_sha256": narration_sha,
            "output_video_sha256": video_sha,
            "render_command": "arena-render --episode test",
            "renderer_version": "arena/test",
        }).encode(),
    }
    for role, content in data.items():
        (folder / names[role]).write_bytes(content)
    return video, video_sha, narration_sha


def test_package_command_hashes_every_role_and_writes_commit_marker_last(tmp_path):
    folder = tmp_path / "package"
    _, video_sha, _ = _write_package(folder)

    marker = package(EPISODE_ID, folder)
    returned = json.loads(marker.read_text(encoding="utf-8"))

    assert marker.name == "return_manifest.json"
    assert returned["schema"] == ingest.RETURN_MANIFEST_SCHEMA
    assert set(returned["files"]) == set(ingest.REQUIRED_ROLES) - {"return_manifest"}
    assert returned["files"]["video"]["sha256"] == video_sha
    for role, record in returned["files"].items():
        path = folder / record["file"]
        assert path.stat().st_size == record["bytes"]
        assert sha256_file(path) == record["sha256"]


def test_package_command_refuses_a_mismatched_source_audio_hash(tmp_path):
    folder = tmp_path / "package"
    _write_package(folder)
    report_path = folder / "render_report.json"
    report = json.loads(report_path.read_text())
    report["input_audio_sha256"] = "b" * 64
    report_path.write_text(json.dumps(report))

    with pytest.raises(PipelineError, match="does not match narration_provenance"):
        package(EPISODE_ID, folder)


def test_package_command_refuses_to_replace_an_existing_marker(tmp_path):
    folder = tmp_path / "package"
    _write_package(folder)
    marker = package(EPISODE_ID, folder)

    with pytest.raises(PipelineError, match="already exists"):
        package(EPISODE_ID, folder)
    assert marker.exists()
