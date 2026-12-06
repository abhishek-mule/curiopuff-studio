"""Ingest an externally rendered episode package from Google Drive.

Arena renders; Drive carries; this module decides whether the package is
admissible. It never renders, never publishes, never approves.

The package is validated *before* anything is promoted into ``episodes/``:

    listing -> plan -> stage (.part, resumable) -> validate -> finalize -> stamp

Every failure leaves the episode untouched and the staging directory intact,
so a retry resumes instead of restarting.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from . import gate, ledger, manifest as mf, media, sheet, states, voice
from .core import (
    EPISODES_DIR,
    INGEST_DIR,
    STAGING_DIR,
    PipelineError,
    assert_not_frozen,
    load_json,
    now_iso,
    save_json,
    sha256_file,
)
from .drive import DriveClient, DriveFile

REPORT_SCHEMA = "curiopuff.ingest/1"
RETURN_MANIFEST_SCHEMA = "curiopuff.arena-return/1"
RENDER_REPORT_SCHEMA = "curiopuff.arena-render/1"
PACKAGE_DIRNAME = "package"

#: Role -> the exact filenames a package must contain. Exact matching, not
#: globbing: a video called ``final.mp4`` is not this episode's video.
ROLE_PATTERNS: dict[str, tuple[str, ...]] = {
    "video": ("{episode_id}.mp4",),
    "cover": ("{episode_id}_cover.jpg",),
    "sidecar": ("{episode_id}.publish.json",),
    "timeline": ("timeline.json",),
    "narration": ("narration_provenance.json",),
    "assets": ("asset_manifest.json",),
    "clearance": ("curio_clearance.json",),
    "master_audio": ("master.m4a",),
    "render_report": ("render_report.json",),
    # Commit marker. Arena uploads this only after every other file.
    "return_manifest": ("return_manifest.json",),
}
REQUIRED_ROLES = tuple(ROLE_PATTERNS)

#: Finder/OS droppings. Ignored, not "unexpected".
IGNORED_NAMES = {".DS_Store", "desktop.ini", "Thumbs.db", "._.DS_Store"}

#: A re-ingest is only legal while the episode is still in one of these states.
#: ``planned`` is included so an operator can initialise a manifest and ingest
#: the render without ever invoking the local studio. The transition is
#: planned -> briefed -> rendered; nothing is rendered locally.
INGESTABLE_STATES = (states.PLANNED, states.BRIEFED, states.RENDERED)

#: The sidecar version we understand. Fail closed on anything else rather than
#: reinterpreting an unknown schema as if it were this one.
SUPPORTED_SIDECAR_VERSIONS = {
    1,
    "1",
    "curiopuff.sidecar/1",
    "curiopuff.publish/1",
}

_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


class PackageError(PipelineError):
    """The package is not the package we asked for."""


# --------------------------------------------------------------------------
# Planning
# --------------------------------------------------------------------------

def expected_names(episode_id: str) -> dict[str, tuple[str, ...]]:
    return {
        role: tuple(p.format(episode_id=episode_id) for p in patterns)
        for role, patterns in ROLE_PATTERNS.items()
    }


def plan(files: list[DriveFile], episode_id: str) -> dict[str, DriveFile]:
    """Map the folder listing onto required roles, or explain exactly why not.

    Rejects missing roles, duplicate roles and unexpected files. A folder
    with a mystery file is not "probably fine": it is a package we did not
    agree on.
    """
    wanted = expected_names(episode_id)
    by_name: dict[str, str] = {}
    for role, names in wanted.items():
        for name in names:
            by_name[name] = role

    chosen: dict[str, DriveFile] = {}
    duplicates: list[str] = []
    unexpected: list[str] = []
    for f in files:
        if not f.name or f.name in IGNORED_NAMES:
            continue
        role = by_name.get(f.name)
        if role is None:
            unexpected.append(f.name)
            continue
        if role in chosen:
            duplicates.append(f"{role}: {chosen[role].name!r} and {f.name!r}")
            continue
        chosen[role] = f

    missing = [role for role in REQUIRED_ROLES if role not in chosen]
    problems: list[str] = []
    if missing:
        problems.append("missing: " + ", ".join(missing))
    if duplicates:
        problems.append("duplicate roles: " + "; ".join(duplicates))
    if unexpected:
        problems.append("unexpected files: " + ", ".join(sorted(unexpected)))
    if problems:
        raise PackageError(
            f"{episode_id} package in Drive is not usable — " + " | ".join(problems),
            hint="Fix the Drive folder. Ingestion never substitutes or ignores "
                 "a file it did not expect.",
        )

    empty = [f"{role} ({chosen[role].name})" for role in REQUIRED_ROLES
             if chosen[role].size == 0]
    if empty:
        raise PackageError(
            "zero-byte artifacts in the package: " + ", ".join(empty),
            hint="A zero-byte file is a failed upload, not evidence.",
        )
    return chosen


# --------------------------------------------------------------------------
# Validation of staged content
# --------------------------------------------------------------------------

def _require_json(path: Path, label: str) -> dict[str, Any]:
    data = load_json(path, None)
    if not isinstance(data, dict):
        raise PackageError(f"{label} ({path.name}) is not a JSON object.")
    return data


def _sidecar_version(sidecar: dict[str, Any]) -> Any:
    for key in ("sidecar_version", "schemaVersion", "schema"):
        value = sidecar.get(key)
        if value not in (None, ""):
            return value
    return None


def _check_identity(episode_id: str, docs: dict[str, dict[str, Any]],
                    video_sha: str) -> None:
    sidecar = docs["sidecar"]

    version = _sidecar_version(sidecar)
    if version is None:
        raise PackageError(
            "the publish sidecar does not declare a schema version.",
            hint="Expected sidecar_version: 1 or schemaVersion: "
                 "\"curiopuff.sidecar/1\". An unversioned sidecar is not "
                 "reinterpreted.",
        )
    normalised = int(version) if isinstance(version, (int, float)) \
        else str(version).strip()
    if normalised not in SUPPORTED_SIDECAR_VERSIONS:
        raise PackageError(
            f"the publish sidecar uses unsupported schema version {version!r}.",
            hint="Curio understands " + ", ".join(
                sorted(str(v) for v in SUPPORTED_SIDECAR_VERSIONS)
            ) + ". Update docs/ARENA-HANDOFF.md and the adapter together.",
        )

    declared = sidecar.get("episode_id") or sidecar.get("episodeId")
    if not declared:
        raise PackageError(
            "the publish sidecar does not declare an episode_id.",
            hint="Observed keys: " + ", ".join(sorted(sidecar)) + ". "
                 "An unnamed package cannot be bound to this episode.",
        )
    if str(declared).strip() != episode_id:
        raise PackageError(
            f"the package is for {declared!r}, not {episode_id!r}.",
            hint="Wrong folder. Nothing was written.",
        )

    # A path in the sidecar is a claim about a sibling file, never an
    # instruction to read outside the package. Reject traversal and any name
    # that is not the exact artifact this episode expects.
    expected_files = {
        "video_file": f"{episode_id}.mp4",
        "cover_file": f"{episode_id}_cover.jpg",
    }
    for key, expected in expected_files.items():
        value = sidecar.get(key)
        if value is None:
            continue
        text = str(value).strip()
        parts = Path(text).parts
        if not text or text != expected or Path(text).name != text or ".." in parts:
            raise PackageError(
                f"sidecar {key} is {text!r}, expected the sibling file {expected!r}.",
                hint="Path traversal and renamed artifacts are refused; the "
                     "package filenames are the contract.",
            )

    for name, doc in docs.items():
        if name == "sidecar":
            continue
        for key in ("episode_id", "episodeId"):
            value = doc.get(key)
            if value and str(value).strip() != episode_id:
                raise PackageError(
                    f"{name} declares episode {value!r}, expected {episode_id!r}."
                )

    claimed = (sidecar.get("content_hash") or sidecar.get("sha256")
               or sidecar.get("video_sha256"))
    if claimed and str(claimed).lower() != video_sha:
        raise PackageError(
            f"the sidecar claims video hash {str(claimed)[:16]}… but the "
            f"downloaded bytes hash to {video_sha[:16]}…",
            hint="The transfer is corrupt or the sidecar belongs to another render.",
        )


def _drive_time(value: str | None, *, label: str) -> Any:
    from datetime import datetime

    if not value:
        raise PackageError(f"Drive omitted modifiedTime for {label}.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PackageError(f"Drive returned an invalid modifiedTime for {label}.") from exc
    if parsed.tzinfo is None:
        raise PackageError(f"Drive returned a timezone-free modifiedTime for {label}.")
    return parsed


def _check_return_manifest(episode_id: str, manifest: dict[str, Any],
                           chosen: dict[str, DriveFile],
                           staged: dict[str, Path]) -> None:
    allowed_fields = {"schema", "episode_id", "created_at", "files"}
    if set(manifest) != allowed_fields:
        raise PackageError("return_manifest.json fields do not match the v1 schema.")
    if manifest.get("schema") != RETURN_MANIFEST_SCHEMA:
        raise PackageError(
            f"return_manifest.json has unsupported schema {manifest.get('schema')!r}.",
            hint=f"Expected {RETURN_MANIFEST_SCHEMA}.",
        )
    if str(manifest.get("episode_id") or "").strip() != episode_id:
        raise PackageError("return_manifest.json episode_id does not match the requested episode.")
    _drive_time(str(manifest.get("created_at") or ""), label="return_manifest.json created_at")

    entries = manifest.get("files")
    expected_roles = set(REQUIRED_ROLES) - {"return_manifest"}
    if not isinstance(entries, dict) or set(entries) != expected_roles:
        missing = sorted(expected_roles - set(entries or {})) if isinstance(entries, dict) else sorted(expected_roles)
        extra = sorted(set(entries or {}) - expected_roles) if isinstance(entries, dict) else []
        raise PackageError(
            "return_manifest.json must list every package role exactly once.",
            hint=f"Missing roles: {missing}; unexpected roles: {extra}.",
        )

    for role in sorted(expected_roles):
        entry = entries.get(role)
        if not isinstance(entry, dict):
            raise PackageError(f"return_manifest.json entry for {role} is not an object.")
        if set(entry) != {"file", "bytes", "sha256"}:
            raise PackageError(f"return_manifest.json entry for {role} does not match the v1 file schema.")
        remote = chosen[role]
        local = staged[role]
        if entry.get("file") != remote.name:
            raise PackageError(f"return_manifest.json names the wrong file for {role}.")
        size = entry.get("bytes")
        if isinstance(size, bool) or not isinstance(size, int) or size != local.stat().st_size:
            raise PackageError(f"return_manifest.json byte count does not match {remote.name}.")
        digest = str(entry.get("sha256") or "")
        actual = sha256_file(local)
        if not _SHA_RE.fullmatch(digest) or digest != actual:
            raise PackageError(f"return_manifest.json SHA-256 does not match {remote.name}.")

    marker_time = _drive_time(chosen["return_manifest"].modified,
                              label="return_manifest.json")
    older = [chosen[role].name for role in sorted(expected_roles)
             if _drive_time(chosen[role].modified, label=chosen[role].name) > marker_time]
    if older:
        raise PackageError(
            "return_manifest.json was not the last package file uploaded.",
            hint="Upload all package files first, then upload return_manifest.json last.",
        )


def _check_render_report(episode_id: str, report: dict[str, Any], *,
                         video_sha: str, narration: dict[str, Any]) -> None:
    required_fields = {"schema", "episode_id", "status", "input_audio_sha256", "output_video_sha256", "render_command", "renderer_version"}
    optional_fields = {"started_at", "completed_at"}
    if not required_fields <= set(report) or set(report) - required_fields - optional_fields:
        raise PackageError("render_report.json fields do not match the v1 schema.")
    if report.get("schema") != RENDER_REPORT_SCHEMA:
        raise PackageError(f"render_report.json must declare schema {RENDER_REPORT_SCHEMA}.")
    if str(report.get("episode_id") or "").strip() != episode_id:
        raise PackageError("render_report.json episode_id does not match the requested episode.")
    if report.get("status") != "PASS":
        raise PackageError("render_report.json status must be PASS.")
    output_sha = str(report.get("output_video_sha256") or "")
    if not _SHA_RE.fullmatch(output_sha) or output_sha != video_sha:
        raise PackageError("render_report.json output_video_sha256 does not match the MP4.")
    narration_sha = str(narration.get("audio_sha256") or "")
    input_sha = str(report.get("input_audio_sha256") or "")
    if not _SHA_RE.fullmatch(narration_sha) or not _SHA_RE.fullmatch(input_sha) or input_sha != narration_sha:
        raise PackageError("render_report.json input_audio_sha256 does not match narration_provenance.json.")
    for field in ("render_command", "renderer_version"):
        if not isinstance(report[field], str) or not report[field].strip():
            raise PackageError(f"render_report.json {field} must be a non-empty string.")
    for field in ("started_at", "completed_at"):
        if field in report:
            _drive_time(str(report[field]), label=f"render_report.json {field}")


def _check_metadata(docs: dict[str, dict[str, Any]]) -> None:
    sidecar = docs["sidecar"]
    yt = sidecar.get("youtube")
    if not isinstance(yt, dict):
        raise PackageError(
            "the publish sidecar has no `youtube` block.",
            hint="Observed keys: " + ", ".join(sorted(sidecar)) + ". "
                 "Metadata is never invented from filenames.",
        )
    raw_title = yt.get("title")
    raw_description = yt.get("description")
    if not isinstance(raw_title, str) or not raw_title.strip():
        raise PackageError("sidecar youtube.title is empty or not a string.")
    if not isinstance(raw_description, str) or not raw_description.strip():
        raise PackageError("sidecar youtube.description is empty or not a string.")
    title = raw_title.strip()
    if len(title) > gate.YOUTUBE_TITLE_HARD_MAX:
        raise PackageError(
            f"sidecar youtube.title is {len(title)} chars; the platform maximum "
            f"is {gate.YOUTUBE_TITLE_HARD_MAX}."
        )

    raw_tags = yt.get("tags")
    if not isinstance(raw_tags, list) or not raw_tags:
        raise PackageError("sidecar youtube.tags must be a non-empty list.")
    tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    if not tags:
        raise PackageError("sidecar youtube.tags is empty.")
    if len(tags) > gate.MAX_TAGS:
        raise PackageError(
            f"sidecar youtube.tags has {len(tags)} entries; the platform maximum "
            f"is {gate.MAX_TAGS}."
        )


def _check_sources(docs: dict[str, dict[str, Any]], manifest_doc: dict[str, Any]) -> list[str]:
    """Sources must exist, appear on the sheet, and match the sidecar.

    Sources are never inferred. A package with no source, or one whose source
    is not on the manifest's topic-sheet row, cannot be uploaded later, so it
    is refused before anything enters ``episodes/``.
    """
    warnings: list[str] = []
    episode_id = str(manifest_doc.get("episode_id") or "")
    manifest_sources = [
        str(s).strip().rstrip("/") for s in (manifest_doc.get("sources") or [])
        if str(s).strip()
    ]
    if not manifest_sources:
        raise PackageError(
            "the episode manifest has no sources.",
            hint="A sourced topic row is required before an external render is "
                 "admissible. Curio never invents a citation.",
        )
    missing = [s for s in manifest_sources if not sheet.source_in_sheet(episode_id, s)]
    if missing:
        raise PackageError(
            "the episode's source is absent from its topic-sheet row: "
            + ", ".join(missing),
            hint="Add the real source to the sheet row first; ingestion does not "
                 "write sources on the operator's behalf.",
        )

    claimed = docs["sidecar"].get("sources")
    if not claimed:
        warnings.append("sidecar declares no sources; the manifest's sheet row is authoritative")
        return warnings
    if not isinstance(claimed, list):
        raise PackageError("sidecar `sources` is not a list.")
    side = {str(s).strip().rstrip("/") for s in claimed if str(s).strip()}
    if side != set(manifest_sources):
        raise PackageError(
            "the package cites different sources than the episode manifest.",
            hint=f"manifest: {sorted(set(manifest_sources))} | sidecar: {sorted(side)}. "
                 "Sources are never silently merged or added.",
        )
    return warnings


def _check_voice(docs: dict[str, dict[str, Any]], narration_path: Path) -> dict[str, Any]:
    record = voice.read_declared(narration_path)

    # If the sidecar also carries a voice block, the two declarations must
    # agree. Two different narrators in one package is a contradiction, not a
    # detail to resolve by preference.
    sidecar_voice = docs["sidecar"].get("voice")
    if isinstance(sidecar_voice, dict):
        for field in voice.DECLARED_FIELDS:
            claimed = sidecar_voice.get(field)
            if not claimed:
                continue
            left = str(claimed).strip().lower()
            right = str(record.get(field) or "").strip().lower()
            if left != right:
                raise PackageError(
                    f"the sidecar and narration_provenance.json disagree on "
                    f"{field}: {claimed!r} vs {record.get(field)!r}.",
                    hint="Provenance is never reconciled by choosing one. Fix "
                         "the producer so both files describe the same voice.",
                )

    report = voice.assess(record)
    if not report["ok"]:
        raise PackageError(
            "declared narration is not publishable: " + "; ".join(report["blocking"]),
            hint="brand/voice_policy.json is applied to the declaration. "
                 "A renderer cannot declare its way past a blocked engine.",
        )
    return report


def _check_cover(path: Path) -> None:
    with open(path, "rb") as fh:
        head = fh.read(2)
    if head != b"\xff\xd8":
        raise PackageError(f"cover {path.name} is not a JPEG.")


def _check_cover_hash(sidecar: dict[str, Any], actual: str) -> None:
    """If the sidecar names a cover hash, it must match the bytes we read."""
    claimed = sidecar.get("cover_sha256") or sidecar.get("cover_hash")
    cover = sidecar.get("cover")
    if not claimed and isinstance(cover, dict):
        claimed = cover.get("sha256") or cover.get("content_hash")
    if claimed and str(claimed).strip().lower() != actual:
        raise PackageError(
            f"the sidecar claims cover hash {str(claimed)[:16]}… but the "
            f"downloaded cover hashes to {actual[:16]}…",
            hint="The transfer is corrupt or the sidecar belongs to another render.",
        )


def _check_master_audio(path: Path) -> None:
    with open(path, "rb") as fh:
        head = fh.read(12)
    if len(head) < 12 or head[4:8] != b"ftyp":
        raise PackageError(f"master audio {path.name} is not an MP4/M4A container.")


def _check_video(path: Path) -> dict[str, Any]:
    info = media.probe(path)
    problems: list[str] = []
    if not info.get("has_video"):
        problems.append("no video stream")
    if not info.get("has_audio"):
        problems.append("no audio stream")
    if (info.get("width"), info.get("height")) != (media.EXPECTED_WIDTH, media.EXPECTED_HEIGHT):
        problems.append(f"{media.frame_size_label(info.get('width'), info.get('height'))}, "
                        f"expected {media.EXPECTED_WIDTH}x{media.EXPECTED_HEIGHT}")
    if info.get("video_codec") != media.EXPECTED_VIDEO_CODEC:
        problems.append(f"video codec {info.get('video_codec')}, expected h264")
    if info.get("audio_codec") != media.EXPECTED_AUDIO_CODEC:
        problems.append(f"audio codec {info.get('audio_codec')}, expected aac")
    duration = info.get("duration_sec") or 0
    if not (media.MIN_DURATION_SEC <= duration <= media.MAX_DURATION_SEC):
        problems.append(f"{duration:.2f}s, outside {media.MIN_DURATION_SEC:.0f}-"
                        f"{media.MAX_DURATION_SEC:.0f}s")
    if problems:
        raise PackageError("video is not admissible: " + "; ".join(problems))
    return info


# --------------------------------------------------------------------------
# Download + finalize
# --------------------------------------------------------------------------

def _staging_path(episode_id: str, role: str, name: str) -> Path:
    return STAGING_DIR / episode_id / f"{role}__{name}"


def _staging_marker(path: Path) -> Path:
    return path.with_name(path.name + ".source.json")


def _source_identity(dfile: DriveFile) -> dict[str, Any]:
    """What a staged file must have come from to be reusable.

    A retry may keep a fully downloaded staging file, but only for the same
    Drive object. A different file id, size or modified time means the package
    changed; the stale bytes are discarded instead of being silently reused.
    """
    return {
        "drive_file_id": dfile.id,
        "name": dfile.name,
        "bytes": dfile.size,
        "modified_time": dfile.modified,
        "md5": dfile.md5,
    }


def _package_dir(episode_id: str) -> Path:
    return EPISODES_DIR / episode_id / PACKAGE_DIRNAME


def _already_ingested(manifest_doc: dict[str, Any], *,
                      expect_sha256: str) -> dict[str, Any] | None:
    """Return the previous report when this exact package is already stamped.

    A duplicate ingest must not re-download, re-stamp, or append a second
    ledger event. If the episode is marked out-of-band and the stamped package
    no longer verifies, refuse instead of pretending the retry is a no-op.
    """
    if manifest_doc.get("state") != states.RENDERED:
        return None
    artifacts = manifest_doc.get("artifacts") or {}
    video = artifacts.get("video") or {}
    if video.get("sha256") != expect_sha256:
        return None
    complete = all(role in artifacts for role in REQUIRED_ROLES)
    if not complete and manifest_doc.get("intake") != sheet.OUT_OF_BAND:
        return None

    problems: list[str] = []
    for role in REQUIRED_ROLES:
        entry = artifacts.get(role) or {}
        path = Path(entry.get("path") or "")
        if not entry.get("path") or not path.exists():
            problems.append(f"{role}: missing on disk")
        elif sha256_file(path) != entry.get("sha256"):
            problems.append(f"{role}: hash changed")
    recorded = (manifest_doc.get("evidence") or {}).get("sha256")
    if not recorded:
        problems.append("manifest has no recorded evidence hash")
    else:
        try:
            current = mf.evidence_sha(manifest_doc)
        except PipelineError as exc:
            problems.append(str(exc))
        else:
            if current != recorded:
                problems.append("the stamped evidence package changed")
    if problems:
        raise PackageError(
            "this episode already holds an ingested package that no longer "
            "verifies: " + "; ".join(problems),
            hint="Ingest never overwrites a verified package. Reject the "
                 "episode first; a new render is new bytes and a new episode.",
        )

    report_entry = artifacts.get("ingest_report") or {}
    report_path = Path(report_entry.get("path") or "")
    if not report_entry.get("path") or not report_path.exists():
        raise PackageError(
            "the episode has a verified package but its ingestion report is missing.",
            hint="Do not re-ingest over it; restore state/ingest/ from backup.",
        )
    prior = load_json(report_path, {}) or {}
    if not isinstance(prior, dict) or prior.get("video_sha256") != expect_sha256:
        raise PackageError(
            "the ingestion report does not describe this video hash.",
            hint="The report is part of the approval evidence; do not hand-edit it.",
        )
    return {**prior, "duplicate": True}


def _download(client: DriveClient, episode_id: str, role: str,
              dfile: DriveFile) -> tuple[Path, dict[str, Any]]:
    """Fetch into staging only. Nothing enters ``episodes/`` here."""
    staged = _staging_path(episode_id, role, dfile.name)
    marker = _staging_marker(staged)
    identity = _source_identity(dfile)

    reusable = staged.exists() and marker.exists()
    prior: dict[str, Any] = {}
    if reusable:
        try:
            prior = load_json(marker, {}) or {}
        except PipelineError:
            prior = {}
        if not isinstance(prior, dict):
            prior = {}
        reusable = all(prior.get(key) == value for key, value in identity.items())
        if reusable and dfile.size is not None and staged.stat().st_size != dfile.size:
            reusable = False
        if reusable:
            # Same Drive object, but the staged bytes could still have been
            # corrupted or swapped locally. The marker records what was
            # downloaded; a mismatch forces a fresh transfer.
            recorded = prior.get("staged_sha256")
            reusable = bool(recorded) and sha256_file(staged) == recorded

    if not reusable:
        staged.unlink(missing_ok=True)
        marker.unlink(missing_ok=True)
        # A stale ``.part`` belongs to the previous object; resuming it would
        # splice two different files together.
        staged.with_name(staged.name + ".part").unlink(missing_ok=True)
        client.download(dfile.id, staged, expected_size=dfile.size)
        identity = {**identity, "staged_sha256": sha256_file(staged)}
        save_json(marker, identity)
        content_sha = identity["staged_sha256"]
    else:
        content_sha = prior["staged_sha256"]

    size = staged.stat().st_size
    if size == 0:
        raise PackageError(
            f"{dfile.name}: downloaded an empty file.",
            hint="A zero-byte artifact is a failed upload, not evidence.",
        )
    if dfile.size is not None and size != dfile.size:
        raise PackageError(
            f"{dfile.name}: downloaded {size} bytes, Drive says {dfile.size}.",
            hint="Incomplete transfer. Retry; the .part file resumes.",
        )
    return staged, {
        "role": role,
        "drive_file_id": dfile.id,
        "name": dfile.name,
        "bytes": size,
        "sha256": content_sha,
        "modified_time": dfile.modified,
        "downloaded_at": now_iso(),
    }


def _finalize(episode_id: str, staged: dict[str, Path],
              items: list[dict[str, Any]]) -> Path:
    """Promote validated staging files into the episode package.

    Every destination is checked before anything moves, so a conflict cannot
    leave a half-replaced package.
    """
    package_dir = _package_dir(episode_id)
    conflicts: list[str] = []
    for item in items:
        dest = package_dir / item["name"]
        if dest.exists() and sha256_file(dest) != item["sha256"]:
            conflicts.append(dest.name)
    if conflicts:
        raise PackageError(
            "refusing to replace verified artifact(s): " + ", ".join(sorted(conflicts)),
            hint="Ingest never overwrites an existing package. If the render "
                 "genuinely changed, reject the episode first — its approval is "
                 "already void.",
        )

    package_dir.mkdir(parents=True, exist_ok=True)
    for item in items:
        src = staged[item["role"]]
        dest = package_dir / item["name"]
        if dest.exists():
            src.unlink(missing_ok=True)
        else:
            os.replace(src, dest)
    return package_dir


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def run(manifest_doc: dict[str, Any], *, folder_id: str, expect_sha256: str,
        client: DriveClient | None = None, dry_run: bool = False) -> dict[str, Any]:
    episode_id = manifest_doc["episode_id"]
    assert_not_frozen(episode_id, action="ingest")

    if not _SHA_RE.match(str(expect_sha256 or "").lower()):
        raise PipelineError(
            "ingest needs the approved video SHA-256 as --expect-sha256.",
            hint="Pass the 64 hex characters of the approved render. Ingestion "
                 "refuses to guess which render is authorized.",
        )
    expect_sha256 = expect_sha256.lower()

    if manifest_doc.get("state") not in INGESTABLE_STATES:
        raise PipelineError(
            f"Cannot ingest into {episode_id!r}: it is {manifest_doc.get('state')!r}.",
            hint="Ingest only while the episode is 'planned', 'briefed' or "
                 "already 'rendered'. For a new render, reject/revise first — "
                 "a new hash voids the old approval by design.",
        )

    if dry_run:
        client = client or DriveClient()
        files = client.list_folder(folder_id)
        chosen = plan(files, episode_id)
        return {
            "schema": REPORT_SCHEMA,
            "episode_id": episode_id,
            "folder_id": folder_id,
            "dry_run": True,
            "plan": [
                {"role": role, "name": chosen[role].name,
                 "drive_file_id": chosen[role].id, "bytes": chosen[role].size}
                for role in REQUIRED_ROLES
            ],
        }

    prior = _already_ingested(manifest_doc, expect_sha256=expect_sha256)
    if prior is not None:
        return prior

    client = client or DriveClient()
    files = client.list_folder(folder_id)
    chosen = plan(files, episode_id)

    package_dir = _package_dir(episode_id)
    staged: dict[str, Path] = {}
    fetched: list[dict[str, Any]] = []
    for role in REQUIRED_ROLES:
        path, item = _download(client, episode_id, role, chosen[role])
        staged[role] = path
        fetched.append(item)

    by_role = {item["role"]: item for item in fetched}

    # -- validate before promoting anything ----------------------------
    docs = {
        "sidecar": _require_json(staged["sidecar"], "publish sidecar"),
        "timeline": _require_json(staged["timeline"], "timeline"),
        "narration": _require_json(staged["narration"], "narration provenance"),
        "assets": _require_json(staged["assets"], "asset manifest"),
        "clearance": _require_json(staged["clearance"], "curio clearance"),
        "render_report": _require_json(staged["render_report"], "Arena render report"),
        "return_manifest": _require_json(staged["return_manifest"], "Arena return manifest"),
    }

    video_sha = by_role["video"]["sha256"]
    if video_sha != expect_sha256:
        raise PackageError(
            f"the downloaded MP4 hashes to {video_sha} but the approved render is "
            f"{expect_sha256}.",
            hint="This is not the approved episode. Nothing was stamped.",
        )

    _check_return_manifest(episode_id, docs["return_manifest"], chosen, staged)
    _check_render_report(episode_id, docs["render_report"],
                         video_sha=video_sha, narration=docs["narration"])
    _check_identity(episode_id, docs, video_sha)
    _check_metadata(docs)
    warnings = _check_sources(docs, manifest_doc)
    voice_report = _check_voice(docs, staged["narration"])
    _check_cover(staged["cover"])
    _check_cover_hash(docs["sidecar"], by_role["cover"]["sha256"])
    _check_master_audio(staged["master_audio"])
    info = _check_video(staged["video"])

    _finalize(episode_id, staged, fetched)

    # -- stamp ---------------------------------------------------------
    for role in REQUIRED_ROLES:
        item = by_role[role]
        extra = {
            "drive_file_id": item["drive_file_id"],
            "drive_folder_id": folder_id,
            "modified_time": item["modified_time"],
            "ingested_at": item["downloaded_at"],
        }
        if role == "video":
            extra.update({
                "duration_sec": info["duration_sec"],
                "width": info["width"],
                "height": info["height"],
                "video_codec": info["video_codec"],
                "audio_codec": info["audio_codec"],
                "fps": info["fps"],
            })
        mf.stamp_artifact(manifest_doc, role, package_dir / item["name"], extra=extra)

    # The gate reads metadata from ``artifacts.metadata``. For an ingested
    # package the publish sidecar *is* the metadata document; pointing at it
    # avoids copying and hashing an identical second file.
    mf.stamp_artifact(manifest_doc, "metadata", package_dir / by_role["sidecar"]["name"])

    studio = manifest_doc.setdefault("studio", {})
    studio["renderer"] = "arena"
    studio["voice_provenance"] = "declared"
    studio["voice_source"] = str((package_dir / by_role["narration"]["name"]).resolve())
    studio["voice_renderer"] = "arena"
    studio["ingest"] = {
        "folder_id": folder_id,
        "at": now_iso(),
        "approved_sha256": expect_sha256,
    }
    # The sheet and the manifest carry the same hard marker, so a priority
    # number or a manual status edit cannot make this episode producible.
    manifest_doc["intake"] = sheet.OUT_OF_BAND

    # ``init`` leaves a manifest at ``planned``. An external render still has
    # to pass through ``briefed`` so the history records that no local render
    # occurred; this is bookkeeping, not a studio invocation.
    if manifest_doc.get("state") == states.PLANNED:
        states.transition(manifest_doc, states.BRIEFED,
                          reason="ingest: external render package")
    states.transition(manifest_doc, states.RENDERED,
                      reason=f"ingested from Drive folder {folder_id}")

    # -- audit key, before anything durable is written -----------------
    key = ledger.idempotency_key(episode_id, "ingested", None, video_sha)
    registered = ledger.has(key)
    if registered is not None:
        raise PipelineError(
            f"the ledger already records an ingest of these bytes at "
            f"{registered.get('ts')}, but the manifest is not stamped.",
            hint="Do not re-download. Inspect state/ledger.jsonl and restore the "
                 "manifest from backup; never rewrite history.",
        )

    package_evidence = mf.evidence_sha(manifest_doc)

    # -- report + final evidence --------------------------------------
    # The report describes the package that was validated. It is written to
    # state/ingest/, stamped as an artifact, and therefore included in the
    # approval evidence hash on the *next* pass.
    report = {
        "schema": REPORT_SCHEMA,
        "episode_id": episode_id,
        "folder_id": folder_id,
        "at": now_iso(),
        "approved_sha256": expect_sha256,
        "video_sha256": video_sha,
        "evidence_sha256": package_evidence,
        "duplicate": False,
        "state": manifest_doc.get("state"),
        "files": fetched,
        "media": info,
        "voice": {
            "provenance": "declared",
            "engine": voice_report.get("engine"),
            "voice": voice_report.get("voice"),
            "license": voice_report.get("license"),
            "source": str((package_dir / by_role["narration"]["name"]).resolve()),
        },
        "warnings": warnings + list(voice_report.get("warnings") or []),
        "document_keys": {name: sorted(doc) for name, doc in docs.items()},
        # Independent, offline re-check. Facts are not required to be accepted
        # yet — that happens at review.
        "gate_preview": gate.check(manifest_doc, require_facts=False),
    }
    report_path = _write_report(report)
    mf.stamp_artifact(
        manifest_doc, "ingest_report", report_path,
        extra={"schema": REPORT_SCHEMA, "approval_evidence_of": package_evidence},
    )

    evidence = mf.evidence_sha(manifest_doc)
    manifest_doc["evidence"] = {
        "sha256": evidence,
        "package_sha256": package_evidence,
        "report_sha256": (manifest_doc["artifacts"]["ingest_report"] or {}).get("sha256"),
        "at": now_iso(),
        "roles": [role for role in mf.EVIDENCE_ROLES
                  if role in (manifest_doc.get("artifacts") or {})],
    }

    # -- audit ---------------------------------------------------------
    ledger.commit({
        "event": "ingested",
        "episode_id": episode_id,
        "platform": None,
        "content_sha256": video_sha,
        "idempotency_key": key,
        "state": manifest_doc.get("state"),
        "data": {
            "folder_id": folder_id,
            "evidence_sha256": evidence,
            "package_sha256": package_evidence,
            "voice_provenance": "declared",
            "files": [{k: item[k] for k in
                       ("role", "name", "drive_file_id", "bytes", "sha256")}
                      for item in fetched],
        },
    })

    return report


def _write_report(report: dict[str, Any]) -> Path:
    episode_id = report["episode_id"]
    folder = INGEST_DIR / episode_id
    folder.mkdir(parents=True, exist_ok=True)
    stamp = report["at"].replace(":", "").replace("-", "")
    digest = str(report.get("video_sha256") or "")[:12]
    path = folder / f"report-{stamp}-{digest}.json"
    save_json(path, report)
    save_json(folder / "latest.json", report)
    return path
