"""Drive ingestion: plan, validate, finalize, stamp, and refuse.

Every test is hermetic. ``tests.fakedrive`` stands in for the Drive API and
ffmpeg builds one real 1080x1920 MP4 for the module.
"""
from __future__ import annotations

import base64
import json
import shutil
from pathlib import Path

import pytest

from pipeline import cli, core, drive, ingest, ledger, manifest as mf, sheet, states
from pipeline.core import PipelineError, sha256_bytes, sha256_file
from pipeline.drive import DriveClient, DriveFile
from tests.conftest import SOURCE, make_video
from tests.fakedrive import FakeSession

INGEST_ID = "zz_ingest_episode"

# A 1x1 JPEG. The ingest check only needs a real JPEG magic; the 1080x1920
# cover contract is enforced by the independent release QC work, not here.
TINY_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAP//////////////////////////////////////////"
    "////////////////////////////////////////////////////2wBDAf//////////////////"
    "////////////////////////////////////////////////////////////wAARCAABAAEDASIA"
    "AhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oA"
    "DAMBAAIQAxAAAAF//8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABBQJ//8QAFBEBAAAA"
    "AAAAAAAAAAAAAAAAAP/aAAgBAwEBPwF//8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAgBAgEB"
    "PwF//8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQAGPwJ//8QAFBABAAAAAAAAAAAAAAAA"
    "AAAAAP/aAAgBAQABPyF//9oADAMBAAIAAwAAABD/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oA"
    "CAEDAQE/EH//xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oACAECAQE/EH//xAAUEAEAAAAAAAAA"
    "AAAAAAAAAAAA/9oACAEBAAE/EH//2Q=="
)


@pytest.fixture(scope="module")
def payload(tmp_path_factory) -> dict[str, bytes]:
    root = tmp_path_factory.mktemp("ingest-payload")
    video = make_video(root / "video.mp4")
    return {
        "video": video.read_bytes(),
        "cover": TINY_JPEG,
        "master_audio": _make_m4a(root / "master.m4a"),
    }


def _make_m4a(path: Path) -> bytes:
    """A tiny M4A container. It is deliberately not a valid audio stream: the
    ingest check only asserts the ``ftyp`` container, not decodability."""
    import struct

    ftyp = b"\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00M4A mp42isom"
    mdat = struct.pack(">I", 8) + b"mdat"
    path.write_bytes(ftyp + mdat)
    return path.read_bytes()


def _ensure_sheet_row(episode_id: str, source: str = SOURCE) -> None:
    if sheet.row(episode_id) is not None:
        return
    import openpyxl

    wb = openpyxl.load_workbook(core.TOPICS_XLSX)
    ws = wb.active
    ws.append([
        episode_id,
        "A test external render",
        "A Test External Render",
        "The package is external",
        source,
        "pending",
        99,
        "",
    ])
    wb.save(core.TOPICS_XLSX)


@pytest.fixture
def ingest_episode(topic_sheet) -> dict:
    _ensure_sheet_row(INGEST_ID)
    shutil.rmtree(core.EPISODES_DIR / INGEST_ID, ignore_errors=True)
    shutil.rmtree(core.STAGING_DIR / INGEST_ID, ignore_errors=True)
    shutil.rmtree(core.INGEST_DIR / INGEST_ID, ignore_errors=True)
    ledger.LEDGER_PATH.unlink(missing_ok=True)

    doc = mf.new(
        INGEST_ID,
        topic="A test external render",
        working_title="A Test External Render",
        sources=[SOURCE],
        key_points=["The package is external"],
    )
    states.transition(doc, states.BRIEFED, reason="test fixture")
    mf.save(doc)
    yield doc
    shutil.rmtree(core.EPISODES_DIR / INGEST_ID, ignore_errors=True)
    shutil.rmtree(core.STAGING_DIR / INGEST_ID, ignore_errors=True)
    shutil.rmtree(core.INGEST_DIR / INGEST_ID, ignore_errors=True)
    ledger.LEDGER_PATH.unlink(missing_ok=True)


def _json_bytes(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True).encode("utf-8")


def _seal_package(files: dict[str, bytes], episode_id: str) -> dict[str, bytes]:
    """Generate the commit marker after every other test package file."""
    roles = {role: ingest.ROLE_PATTERNS[role][0].format(episode_id=episode_id)
             for role in files}
    files.pop("return_manifest", None)
    files["return_manifest"] = _json_bytes({
        "schema": ingest.RETURN_MANIFEST_SCHEMA,
        "episode_id": episode_id,
        "created_at": "2026-12-05T00:00:00+00:00",
        "files": {
            role: {"file": roles[role], "bytes": len(content),
                   "sha256": sha256_bytes(content)}
            for role, content in files.items()
        },
    })
    return files


def build_package(payload: dict[str, bytes], episode_id: str = INGEST_ID,
                  *, video: bytes | None = None,
                  cover: bytes | None = None,
                  narration: dict | None = None,
                  sidecar_updates: dict | None = None,
                  omit: tuple[str, ...] = ()) -> dict[str, bytes]:
    video = video if video is not None else payload["video"]
    cover = cover if cover is not None else payload["cover"]
    sidecar = {
        "episode_id": episode_id,
        "schemaVersion": "curiopuff.sidecar/1",
        "content_hash": sha256_bytes(video),
        "cover_sha256": sha256_bytes(cover),
        "video_file": f"{episode_id}.mp4",
        "cover_file": f"{episode_id}_cover.jpg",
        "youtube": {
            "title": "Why a test phone seems to vibrate",
            "description": "A test package with an explicit source.",
            "tags": ["test", "curiopuff"],
        },
        "instagram": {
            "caption": "A test package.",
            "thumbOffsetMs": 1000,
        },
        "sources": [SOURCE],
        "voice": {
            "engine": "kokoro",
            "voice": "am_michael",
            "license": "apache-2.0",
        },
    }
    if sidecar_updates:
        sidecar.update(sidecar_updates)
    narration_doc = dict(narration or {
        "engine": "kokoro",
        "voice": "am_michael",
        "license": "apache-2.0",
    })
    narration_doc.setdefault("audio_sha256", sha256_bytes(b"source narration wav"))
    files = {
        "video": video,
        "cover": cover,
        "sidecar": _json_bytes(sidecar),
        "timeline": _json_bytes({"episode_id": episode_id, "scenes": []}),
        "narration": _json_bytes(narration_doc),
        "assets": _json_bytes({"episode_id": episode_id, "assets": []}),
        "clearance": _json_bytes({"episode_id": episode_id, "status": "CLEAR"}),
        "master_audio": payload["master_audio"],
    }
    files["render_report"] = _json_bytes({
        "schema": ingest.RENDER_REPORT_SCHEMA,
        "episode_id": episode_id,
        "status": "PASS",
        "input_audio_sha256": narration_doc["audio_sha256"],
        "output_video_sha256": sha256_bytes(video),
        "render_command": "arena-render episode --id test",
        "renderer_version": "arena-render/test",
    })
    for role in omit:
        files.pop(role, None)
    if "return_manifest" in omit:
        return files
    return _seal_package(files, episode_id)


def make_session(files: dict[str, bytes], episode_id: str = INGEST_ID,
                 *, extra_listing: list[dict] | None = None) -> FakeSession:
    listing: list[dict] = []
    contents: dict[str, bytes] = {}
    for role, content in files.items():
        name = ingest.ROLE_PATTERNS[role][0].format(episode_id=episode_id)
        file_id = f"id-{role}"
        listing.append({
            "id": file_id,
            "name": name,
            "size": str(len(content)),
            "mimeType": "application/octet-stream",
            "modifiedTime": "2026-12-02T00:00:00Z",
        })
        contents[file_id] = content
    if extra_listing:
        listing.extend(extra_listing)
    return FakeSession(files=contents, listing=listing)


def run_ingest(doc: dict, files: dict[str, bytes], *,
               expect_sha256: str | None = None,
               episode_id: str = INGEST_ID,
               dry_run: bool = False) -> dict:
    session = make_session(files, episode_id)
    client = DriveClient(session=session, sleep=lambda _seconds: None)
    return ingest.run(
        doc,
        folder_id="folder-id",
        expect_sha256=expect_sha256 or sha256_bytes(files["video"]),
        client=client,
        dry_run=dry_run,
    )


# --------------------------------------------------------------------------
# Plan
# --------------------------------------------------------------------------

def _drivefile(name: str, size: int = 10) -> DriveFile:
    return DriveFile(id=name, name=name, size=size,
                     mime_type=None, md5=None, modified=None)


def test_plan_maps_every_required_role():
    files = [_drivefile(name.format(episode_id=INGEST_ID), 10)
             for names in ingest.expected_names(INGEST_ID).values()
             for name in names]
    chosen = ingest.plan(files, INGEST_ID)
    assert set(chosen) == set(ingest.REQUIRED_ROLES)


def test_plan_refuses_missing_role():
    files = [_drivefile(name.format(episode_id=INGEST_ID), 10)
             for role, names in ingest.expected_names(INGEST_ID).items()
             if role != "timeline" for name in names]
    with pytest.raises(ingest.PackageError, match="missing: timeline"):
        ingest.plan(files, INGEST_ID)


def test_plan_refuses_duplicate_roles():
    name = ingest.ROLE_PATTERNS["video"][0].format(episode_id=INGEST_ID)
    others = [_drivefile(n.format(episode_id=INGEST_ID), 10)
              for role, names in ingest.expected_names(INGEST_ID).items()
              if role != "video" for n in names]
    with pytest.raises(ingest.PackageError, match="duplicate roles"):
        ingest.plan([_drivefile(name, 10), _drivefile(name, 10), *others], INGEST_ID)


def test_plan_refuses_unexpected_files():
    files = [_drivefile(n.format(episode_id=INGEST_ID), 10)
             for names in ingest.expected_names(INGEST_ID).values() for n in names]
    with pytest.raises(ingest.PackageError, match="unexpected files: README.txt"):
        ingest.plan([*files, _drivefile("README.txt", 4)], INGEST_ID)


def test_plan_refuses_zero_byte_files():
    files = [_drivefile(n.format(episode_id=INGEST_ID), 0 if role == "cover" else 10)
             for role, names in ingest.expected_names(INGEST_ID).items() for n in names]
    with pytest.raises(ingest.PackageError, match="zero-byte"):
        ingest.plan(files, INGEST_ID)


# --------------------------------------------------------------------------
# Happy path and evidence
# --------------------------------------------------------------------------

def test_happy_path_stamps_everything_and_never_approves(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload)
    report = run_ingest(doc, files)

    assert report["duplicate"] is False
    assert doc["state"] == states.RENDERED
    assert doc["intake"] == sheet.OUT_OF_BAND
    assert set(ingest.REQUIRED_ROLES) <= set(doc["artifacts"])
    assert doc["artifacts"]["video"]["sha256"] == sha256_bytes(files["video"])
    assert doc["approvals"] == {"youtube": None, "instagram": None}
    assert not (doc.get("publishes") or {}).get("youtube")
    assert doc["studio"]["voice_provenance"] == "declared"
    assert doc["evidence"]["sha256"]

    events = ledger.read()
    assert [event["event"] for event in events] == ["ingested"]
    assert not any("publish" in str(event.get("event")) for event in events)

    voice = next(c for c in report["gate_preview"]["checks"] if c["id"] == "voice")
    assert voice["ok"] and voice["warn"]
    assert "DECLARED" in voice["detail"]


def test_ingest_again_is_a_noop_and_does_not_append_a_second_event(ingest_episode,
                                                                  payload):
    doc = ingest_episode
    files = build_package(payload)
    run_ingest(doc, files)
    mf.save(doc)

    loaded = mf.load(INGEST_ID)
    again = run_ingest(loaded, files)

    assert again["duplicate"] is True
    assert len(ledger.read()) == 1
    assert len(ledger.for_episode(INGEST_ID)) == 1
    assert loaded["state"] == states.RENDERED


def test_changing_the_cover_voids_an_approval(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload)
    run_ingest(doc, files)
    mf.record_approval(doc, phrase="APPROVE YOUTUBE PRIVATE",
                       platform="youtube", reviewer="operator")
    assert mf.approval_valid(doc, "youtube")[0]

    cover = mf.artifact_path(doc, "cover")
    cover.write_bytes(TINY_JPEG + b"\x00")
    ok, detail = mf.approval_valid(doc, "youtube")
    assert not ok
    assert "evidence package" in detail


def test_changing_the_ingestion_report_voids_an_approval(ingest_episode, payload):
    doc = ingest_episode
    run_ingest(doc, build_package(payload))
    mf.record_approval(doc, phrase="APPROVE YOUTUBE PRIVATE",
                       platform="youtube", reviewer="operator")
    report_path = mf.artifact_path(doc, "ingest_report")
    report_path.write_text(report_path.read_text() + "\n")

    ok, detail = mf.approval_valid(doc, "youtube")
    assert not ok
    assert "evidence package" in detail


# --------------------------------------------------------------------------
# Refusals
# --------------------------------------------------------------------------

def _assert_nothing_written(doc: dict) -> None:
    assert doc["state"] == states.BRIEFED
    assert not doc.get("artifacts")
    assert ledger.read() == []


def test_wrong_episode_id_is_refused_and_nothing_is_written(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload, sidecar_updates={"episode_id": "another_episode"})
    with pytest.raises(ingest.PackageError, match="not 'zz_ingest_episode'"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_wrong_video_hash_is_refused(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload)
    with pytest.raises(ingest.PackageError, match="approved render"):
        run_ingest(doc, files, expect_sha256=sha256_bytes(b"not-the-video"))
    _assert_nothing_written(doc)


def test_sidecar_content_hash_mismatch_is_refused(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload, sidecar_updates={"content_hash": "0" * 64})
    with pytest.raises(ingest.PackageError, match="claims video hash"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_return_manifest_hash_mismatch_is_refused(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload)
    files["cover"] = files["cover"][:-1] + bytes([files["cover"][-1] ^ 1])
    with pytest.raises(ingest.PackageError, match="SHA-256 does not match"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_return_manifest_must_be_newest_drive_file(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload)
    session = make_session(files)
    for item in session.pages[0]["files"]:
        if item["name"] == "return_manifest.json":
            item["modifiedTime"] = "2026-12-01T00:00:00Z"
    client = DriveClient(session=session, sleep=lambda _seconds: None)
    with pytest.raises(ingest.PackageError, match="not the last package file"):
        ingest.run(doc, folder_id="folder-id",
                   expect_sha256=sha256_bytes(files["video"]), client=client)
    _assert_nothing_written(doc)


def test_render_report_must_match_input_narration_hash(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload)
    report = json.loads(files["render_report"])
    report["input_audio_sha256"] = "0" * 64
    files["render_report"] = _json_bytes(report)
    _seal_package(files, INGEST_ID)
    with pytest.raises(ingest.PackageError, match="does not match narration_provenance"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_unknown_sidecar_version_is_refused(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload, sidecar_updates={"schemaVersion": "curiopuff.sidecar/99"})
    with pytest.raises(ingest.PackageError, match="unsupported schema version"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_path_traversal_in_video_file_is_refused(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload, sidecar_updates={"video_file": "../escape.mp4"})
    with pytest.raises(ingest.PackageError, match="path traversal|expected the sibling"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_missing_youtube_metadata_is_refused(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload, sidecar_updates={"youtube": {
        "title": "", "description": "x", "tags": ["t"],
    }})
    with pytest.raises(ingest.PackageError, match="youtube.title is empty"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_sources_superset_is_refused(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload, sidecar_updates={
        "sources": [SOURCE, "https://example.com/extra"],
    })
    with pytest.raises(ingest.PackageError, match="different sources"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_blocked_declared_voice_is_refused(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload, narration={
        "engine": "edge-tts",
        "voice": "en-US-JennyNeural",
        "license": "under_review",
    }, sidecar_updates={"voice": {
        "engine": "edge-tts",
        "voice": "en-US-JennyNeural",
        "license": "under_review",
    }})
    with pytest.raises(ingest.PackageError, match="not publishable"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_disagreeing_voice_declarations_are_refused(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload, narration={
        "engine": "kokoro", "voice": "am_michael", "license": "apache-2.0",
    }, sidecar_updates={"voice": {
        "engine": "fish", "voice": "am_michael", "license": "apache-2.0",
    }})
    with pytest.raises(ingest.PackageError, match="disagree on engine"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_invalid_cover_is_refused(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload, cover=b"not-a-jpeg")
    with pytest.raises(ingest.PackageError, match="not a JPEG"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_invalid_master_audio_is_refused(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload)
    files["master_audio"] = b"not-an-mp4"
    _seal_package(files, INGEST_ID)
    with pytest.raises(ingest.PackageError, match="not an MP4/M4A"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_wrong_resolution_is_refused_with_a_media_error(ingest_episode, tmp_path,
                                                        payload):
    doc = ingest_episode
    wrong = make_video(tmp_path / "wrong.mp4", size="720x1280").read_bytes()
    files = build_package(payload, video=wrong)
    with pytest.raises(ingest.PackageError, match="not admissible.*expected 1080x1920"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_incomplete_transfer_is_refused(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload)
    session = make_session(files)
    # Claim more bytes than the transport can deliver. The download must not
    # silently finalize a truncated artifact.
    for item in session.pages[0]["files"]:
        if item["name"].endswith(".mp4"):
            item["size"] = str(int(item["size"]) + 10)
    client = DriveClient(session=session, sleep=lambda _seconds: None)
    with pytest.raises(PipelineError, match="stopped at"):
        ingest.run(doc, folder_id="folder-id",
                   expect_sha256=sha256_bytes(files["video"]), client=client)
    _assert_nothing_written(doc)


# --------------------------------------------------------------------------
# CLI, out-of-band, frozen
# --------------------------------------------------------------------------

def test_cmd_ingest_dry_run_prints_all_roles_without_downloading(
        ingest_episode, payload, monkeypatch, capsys):
    files = build_package(payload)
    session = make_session(files)
    fake_client = DriveClient(session=session, sleep=lambda _seconds: None)
    monkeypatch.setattr(drive, "DriveClient", lambda: fake_client)

    code = cli.main([
        "ingest", INGEST_ID,
        "--folder-id", "folder-id",
        "--expect-sha256", sha256_bytes(files["video"]),
        "--dry-run", "--json",
    ])

    assert code == 0
    payload_out = json.loads(capsys.readouterr().out)
    assert payload_out["dry_run"] is True
    assert len(payload_out["plan"]) == len(ingest.REQUIRED_ROLES)
    assert session.download_starts == []


def test_out_of_band_is_never_producible(ingest_episode, topic_sheet):
    doc = mf.load(INGEST_ID)
    doc["intake"] = sheet.OUT_OF_BAND
    with pytest.raises(PipelineError, match="out-of-band"):
        cli._assert_producible(doc)

    sheet.set_status(INGEST_ID, sheet.OUT_OF_BAND)
    assert sheet.is_out_of_band(INGEST_ID)
    assert sheet.next_pending()["episode_id"] != INGEST_ID
    assert all(r["episode_id"] != INGEST_ID for r in sheet.top_priority_ties())


def test_sheet_projection_of_approved_is_platform_specific():
    from pipeline import cli as cli_module

    assert "approved" not in sheet.STATE_TO_STATUS
    yt = {"phrase": "APPROVE YOUTUBE PRIVATE", "content_sha256": "a" * 64}
    ig = {"phrase": "APPROVE INSTAGRAM", "content_sha256": "a" * 64}
    doc = {"state": "approved", "approvals": {"youtube": yt, "instagram": None}}
    assert cli_module._sheet_status(doc) == "approved_youtube_private"
    doc["approvals"]["instagram"] = ig
    assert cli_module._sheet_status(doc) == "approved_both"
    doc["approvals"] = {"youtube": None, "instagram": ig}
    assert cli_module._sheet_status(doc) == "approved_instagram"
    doc["approvals"] = {"youtube": None, "instagram": None}
    assert cli_module._sheet_status(doc) == "needs_review"


def test_frozen_episode_is_refused_by_every_write_entry_point(topic_sheet, capsys):
    frozen = "ep03_phantom_vibration"
    with pytest.raises(PipelineError, match="frozen episode"):
        core.assert_not_frozen(frozen)
    with pytest.raises(PipelineError, match="frozen episode"):
        sheet.set_status(frozen, "pending")
    with pytest.raises(PipelineError, match="frozen episode"):
        ingest.run({"episode_id": frozen, "state": states.BRIEFED},
                   folder_id="folder-id", expect_sha256="a" * 64)

    assert cli.main(["init", frozen]) == 1
    assert "frozen episode" in capsys.readouterr().out


def test_plan_ignores_finder_droppings():
    files = [_drivefile(n.format(episode_id=INGEST_ID), 10)
             for names in ingest.expected_names(INGEST_ID).values() for n in names]
    chosen = ingest.plan([*files, _drivefile(".DS_Store", 12)], INGEST_ID)
    assert set(chosen) == set(ingest.REQUIRED_ROLES)


# --------------------------------------------------------------------------
# Staging freshness and source admissibility
# --------------------------------------------------------------------------

def test_staging_reuse_requires_the_same_source_and_uncorrupted_bytes(ingest_episode):
    source_id = "id-staged-timeline"
    name = "timeline.json"
    session = FakeSession(files={source_id: b"AAAA"})
    client = DriveClient(session=session, sleep=lambda _seconds: None)
    first = DriveFile(id=source_id, name=name, size=4, mime_type=None,
                      md5="md5-a", modified="2026-12-02T00:00:00Z")

    path, item = ingest._download(client, INGEST_ID, "timeline", first)
    assert path.read_bytes() == b"AAAA"
    assert item["sha256"] == sha256_bytes(b"AAAA")

    # A same-size local corruption must force a fresh transfer, not be reused.
    path.write_bytes(b"XXXX")
    path_again, item_again = ingest._download(client, INGEST_ID, "timeline", first)
    assert path_again.read_bytes() == b"AAAA"
    assert item_again["sha256"] == item["sha256"]

    # The same Drive id with different bytes and metadata is a different source.
    session.files[source_id] = b"BBBB"
    changed = DriveFile(id=source_id, name=name, size=4, mime_type=None,
                        md5="md5-b", modified=first.modified)
    path_changed, item_changed = ingest._download(client, INGEST_ID, "timeline", changed)
    assert path_changed.read_bytes() == b"BBBB"
    assert item_changed["sha256"] == sha256_bytes(b"BBBB")
    assert item_changed["sha256"] != item["sha256"]


def test_manifest_source_must_appear_on_the_sheet(ingest_episode, payload):
    doc = ingest_episode
    invented = "https://example.com/not-on-the-sheet"
    doc["sources"] = [invented]
    files = build_package(payload, sidecar_updates={"sources": [invented]})
    with pytest.raises(ingest.PackageError, match="absent from its topic-sheet row"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def test_manifest_without_sources_is_refused(ingest_episode, payload):
    doc = ingest_episode
    doc["sources"] = []
    with pytest.raises(ingest.PackageError, match="manifest has no sources"):
        run_ingest(doc, build_package(payload))
    _assert_nothing_written(doc)


def test_tags_must_be_a_non_empty_list(ingest_episode, payload):
    doc = ingest_episode
    files = build_package(payload, sidecar_updates={"youtube": {
        "title": "A title",
        "description": "A description",
        "tags": "not-a-list",
    }})
    with pytest.raises(ingest.PackageError, match="tags must be a non-empty list"):
        run_ingest(doc, files)
    _assert_nothing_written(doc)


def _raw_set_sheet_status(episode_id: str, status: str) -> None:
    import openpyxl

    wb = openpyxl.load_workbook(core.TOPICS_XLSX)
    ws = wb.active
    header = [c.value for c in ws[1]]
    id_col = header.index("episode_id") + 1
    status_col = header.index("status") + 1
    for row in range(2, ws.max_row + 1):
        if ws.cell(row=row, column=id_col).value == episode_id:
            ws.cell(row=row, column=status_col, value=status)
            wb.save(core.TOPICS_XLSX)
            return
    raise AssertionError(f"{episode_id} not in the sheet")


def test_manifest_out_of_band_survives_a_manual_pending_edit(ingest_episode):
    doc = mf.load(INGEST_ID)
    doc["intake"] = sheet.OUT_OF_BAND
    mf.save(doc)

    _raw_set_sheet_status(INGEST_ID, "pending")
    assert sheet.row(INGEST_ID)["status"] == "pending"
    assert all(r["episode_id"] != INGEST_ID for r in sheet.top_priority_ties())
    selected = sheet.next_pending()
    assert selected is None or selected["episode_id"] != INGEST_ID


def test_out_of_band_cannot_be_downgraded_back_into_the_queue(ingest_episode):
    sheet.set_status(INGEST_ID, sheet.OUT_OF_BAND)
    with pytest.raises(PipelineError, match="cannot be moved back"):
        sheet.set_status(INGEST_ID, "pending")
    assert sheet.row(INGEST_ID)["status"] == sheet.OUT_OF_BAND


# --------------------------------------------------------------------------
# Every evidence role is bound, not just the MP4
# --------------------------------------------------------------------------

@pytest.mark.parametrize("role", [
    "sidecar", "timeline", "narration", "assets", "clearance",
    "master_audio", "render_report", "return_manifest", "ingest_report",
])
def test_changing_any_evidence_role_voids_an_approval(ingest_episode, payload, role):
    doc = ingest_episode
    run_ingest(doc, build_package(payload))
    mf.record_approval(doc, phrase="APPROVE YOUTUBE PRIVATE",
                       platform="youtube", reviewer="operator")
    assert mf.approval_valid(doc, "youtube")[0]

    artifact = mf.artifact_path(doc, role)
    artifact.write_bytes(artifact.read_bytes() + b" ")
    ok, detail = mf.approval_valid(doc, "youtube")
    assert not ok
    assert "evidence package" in detail


# --------------------------------------------------------------------------
# Frozen history: every CLI write path refuses before touching disk
# --------------------------------------------------------------------------

_FROZEN_CLI_CALLS = [
    ["init", "ep03_phantom_vibration"],
    ["preview", "ep03_phantom_vibration"],
    ["produce", "ep03_phantom_vibration", "--dry-run"],
    ["facts", "ep03_phantom_vibration"],
    ["approve", "ep03_phantom_vibration", "--phrase", "APPROVE YOUTUBE PRIVATE"],
    ["reject", "ep03_phantom_vibration", "--phrase", "REVISE", "--reason", "x"],
    ["publish", "ep03_phantom_vibration", "--platform", "youtube", "--dry-run"],
    ["migrate", "ep03_phantom_vibration"],
    ["ingest", "ep03_phantom_vibration", "--folder-id", "folder-id",
     "--expect-sha256", "a" * 64],
]


@pytest.mark.parametrize("argv", _FROZEN_CLI_CALLS)
def test_frozen_episode_is_refused_by_every_cli_write_path(argv, topic_sheet, capsys):
    assert cli.main(argv) == 1
    assert "frozen episode" in capsys.readouterr().out


def test_manifest_api_refuses_to_write_or_approve_frozen_history(topic_sheet):
    frozen = mf.new(
        "ep03_phantom_vibration",
        topic="published history",
        working_title="Published history",
        sources=[SOURCE],
    )
    with pytest.raises(PipelineError, match="frozen episode"):
        mf.save(frozen)
    with pytest.raises(PipelineError, match="frozen episode"):
        mf.record_approval(frozen, phrase="APPROVE YOUTUBE PRIVATE",
                           platform="youtube", reviewer="operator")
    with pytest.raises(PipelineError, match="frozen episode"):
        mf.clear_approvals(frozen, reason="test")
