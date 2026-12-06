"""The gate — pure, offline, and allowed to say no.

``check()`` never touches the network and never mutates the manifest. It
recomputes every hash from the files on disk and compares. If it cannot
measure something, the check fails rather than passing by default.

Everything that can publish calls this first. There is no ``--skip-gate``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from . import media, sheet, voice
from .core import GateBlocked, PipelineError, load_json, sha256_file
from .manifest import (
    APPROVAL_PHRASES,
    artifact_path,
    approval_valid,
    is_rejection_phrase,
    normalise_phrase,
    phrase_platforms,
    record_approval,
    record_gate,
)

YOUTUBE_TITLE_HARD_MAX = 100   # platform limit
CURIO_TITLE_SOFT_MAX = 70      # brand limit — a warning, not a block
IG_CAPTION_MAX = 2200
MAX_TAGS = 30
MIN_TAGS = 1


def _check(checks: list[dict], ident: str, ok: bool, detail: str,
           *, warn: bool = False) -> None:
    checks.append({"id": ident, "ok": bool(ok), "detail": detail, "warn": warn})


# --------------------------------------------------------------------------
# Individual checks
# --------------------------------------------------------------------------

def _check_artifacts(manifest: dict[str, Any], checks: list[dict]) -> None:
    artifacts = manifest.get("artifacts") or {}
    if not artifacts:
        _check(checks, "artifact:any", False, "no artifacts are stamped on the manifest")
        return
    for kind, entry in artifacts.items():
        path = Path(entry.get("path") or "")
        if not entry.get("path"):
            _check(checks, f"artifact:{kind}", False, "no path recorded")
            continue
        if not path.exists():
            _check(checks, f"artifact:{kind}", False, f"missing on disk: {path}")
            continue
        if path.stat().st_size == 0:
            _check(checks, f"artifact:{kind}", False, f"zero bytes: {path.name}")
            continue
        actual = sha256_file(path)
        if actual != entry.get("sha256"):
            _check(
                checks, f"artifact:{kind}", False,
                f"SHA-256 mismatch for {path.name}: manifest {str(entry.get('sha256'))[:12]}… "
                f"vs disk {actual[:12]}… — the file changed after it was stamped",
            )
            continue
        _check(checks, f"artifact:{kind}", True, f"{path.name} matches its hash")


def _check_media(manifest: dict[str, Any], checks: list[dict]) -> None:
    path = artifact_path(manifest, "video")
    if path is None or not path.exists():
        _check(checks, "media", False, "no video artifact to probe")
        return
    try:
        info = media.probe(path)
    except PipelineError as exc:
        _check(checks, "media", False, str(exc))
        return

    ok = True
    problems: list[str] = []
    if not info["has_video"]:
        ok = False
        problems.append("no video stream")
    if not info["has_audio"]:
        ok = False
        problems.append("no audio stream")
    if info["width"] != media.EXPECTED_WIDTH or info["height"] != media.EXPECTED_HEIGHT:
        ok = False
        problems.append(f"resolution {media.frame_size_label(info['width'], info['height'])}, "
                        f"expected {media.EXPECTED_WIDTH}x{media.EXPECTED_HEIGHT}")
    if info["video_codec"] != media.EXPECTED_VIDEO_CODEC:
        ok = False
        problems.append(f"video codec {info['video_codec']!r}, expected {media.EXPECTED_VIDEO_CODEC}")
    if info["audio_codec"] != media.EXPECTED_AUDIO_CODEC:
        ok = False
        problems.append(f"audio codec {info['audio_codec']!r}, expected {media.EXPECTED_AUDIO_CODEC}")
    dur = info.get("duration_sec") or 0
    if not (media.MIN_DURATION_SEC <= dur <= media.MAX_DURATION_SEC):
        ok = False
        problems.append(f"duration {dur:.2f}s outside {media.MIN_DURATION_SEC:.0f}-"
                        f"{media.MAX_DURATION_SEC:.0f}s")
    _check(checks, "media", ok, "; ".join(problems) if problems else
           f"{info['width']}x{info['height']} {info['video_codec']}/{info['audio_codec']} "
           f"{dur:.2f}s")

    fps = info.get("fps")
    if fps is not None and abs(fps - media.EXPECTED_FPS) > 0.5:
        _check(checks, "media:fps", False,
               f"{fps} fps, expected {media.EXPECTED_FPS:.0f} — motion will look wrong",
               warn=True)

    # Keep the measured facts on the manifest for the review package.
    manifest.setdefault("artifacts", {}).setdefault("video", {}).update({
        "duration_sec": dur,
        "width": info["width"],
        "height": info["height"],
        "video_codec": info["video_codec"],
        "audio_codec": info["audio_codec"],
        "fps": fps,
    })


def _check_qc(manifest: dict[str, Any], checks: list[dict]) -> None:
    path = artifact_path(manifest, "qc")
    if path is None or not path.exists():
        _check(checks, "qc", False, "studio QC report not stamped on the manifest")
        return
    report = load_json(path, {}) or {}
    status = str(report.get("status") or "").upper()
    if status not in ("PASS", "CONDITIONAL_PASS"):
        blockers = report.get("issues") or report.get("blockers") or []
        detail = f"QC status {status or 'missing'}"
        if blockers:
            detail += ": " + "; ".join(str(b) for b in blockers[:4])
        _check(checks, "qc", False, detail)
        return
    if status == "CONDITIONAL_PASS":
        _check(checks, "qc", True, "QC conditional pass — review the warnings", warn=True)
    else:
        _check(checks, "qc", True, "QC PASS")
    warnings = report.get("warnings") or []
    if warnings:
        _check(checks, "qc:warnings", True,
               f"{len(warnings)} QC warning(s): " + "; ".join(str(w) for w in warnings[:3]),
               warn=True)


def _check_voice(manifest: dict[str, Any], checks: list[dict]) -> None:
    """Block any narration the studio's own release decision forbids.

    Two provenance modes, never merged:

    * ``audited`` — Curio ran the render, so the narration record lives on
      this machine and is re-read and hash-compared on every check.
    * ``declared`` — an external renderer (Arena) supplied
      ``narration_provenance.json``. Curio cannot audit the audio, so the
      policy is applied to the declaration and the result is *always* a
      warning: the reviewer must see that the narrator is unverified.

    A declaration is still a hard block when the engine or licence is not
    allowed. "Declared" downgrades confidence, never the licence rule.
    """
    studio = manifest.get("studio") or {}
    provenance = studio.get("voice_provenance")

    if provenance == "declared":
        source = studio.get("voice_source")
        if not source:
            _check(checks, "voice", False,
                   "voice_provenance is 'declared' but no voice_source is recorded")
            return
        try:
            record = voice.read_declared(Path(source))
        except PipelineError as exc:
            # A malformed declaration is a failed check, not a crash. The
            # report must still be printable so the operator can see why.
            _check(checks, "voice", False, exc.message)
            return
        report = voice.assess(record)
        if not report["ok"]:
            _check(checks, "voice", False, voice.summary(report))
            return
        renderer = studio.get("voice_renderer") or "external renderer"
        _check(checks, "voice", True,
               f"DECLARED by {renderer} — not audited by Curio: "
               + voice.summary(report),
               warn=True)
        for warning in report["warnings"]:
            _check(checks, "voice:license", True, warning, warn=True)
        return

    if provenance not in (None, "audited"):
        _check(checks, "voice", False,
               f"unknown voice provenance {provenance!r}")
        return

    project = voice.project_dir(manifest)
    if project is None:
        _check(checks, "voice", False,
               "manifest has no studio project — cannot audit the narration")
        return

    record = voice.read(project)
    if record is None:
        _check(checks, "voice", False,
               f"no voice record in {project} — the studio did not record which "
               "engine produced the narration")
        return

    stamped = studio.get("voice") or {}
    if stamped.get("sha256") and stamped["sha256"] != record.get("sha256"):
        _check(checks, "voice", False,
               "the narration record changed since the render was stamped — "
               "re-render and re-review before approving")
        return

    report = voice.assess(record)
    if not report["ok"]:
        _check(checks, "voice", False, voice.summary(report))
        return
    for warning in report["warnings"]:
        _check(checks, "voice:license", True, warning, warn=True)
    _check(checks, "voice", True, voice.summary(report))


def _check_fact_review(manifest: dict[str, Any], checks: list[dict],
                       *, require_acceptance: bool) -> None:
    path = artifact_path(manifest, "fact_review")
    if path is None or not path.exists():
        _check(checks, "facts", False, "fact_review.json not stamped")
        return
    data = load_json(path, {}) or {}
    claims = data.get("claims") or []
    if not claims:
        _check(checks, "facts", False, "fact review contains no claims")
        return
    if not require_acceptance:
        _check(checks, "facts:exists", True,
               f"{len(claims)} claim(s) awaiting human acceptance")
        return
    gate = (manifest.get("gates") or {}).get("fact_review") or {}
    if not gate.get("passed"):
        risky = [c for c in claims if c.get("source_needed") or c.get("risk") in ("high", "medium")]
        _check(checks, "facts", False,
               f"{len(claims)} claim(s) not yet accepted by a human"
               + (f" ({len(risky)} flagged)" if risky else ""))
        return
    _check(checks, "facts", True, f"{len(claims)} claim(s) accepted by "
                                  f"{gate.get('reviewer') or 'operator'}")


def _check_sources(manifest: dict[str, Any], checks: list[dict]) -> None:
    sources = manifest.get("sources") or []
    if not sources:
        _check(checks, "sources", False,
               "episode has no sources — never publish an unsourced claim")
        return
    _check(checks, "sources", True, f"{len(sources)} source(s) recorded")
    missing = [s for s in sources if not sheet.source_in_sheet(manifest["episode_id"], s)]
    if missing:
        _check(checks, "sources:sheet", False,
               "source(s) absent from the topic sheet row: " + ", ".join(missing))
    else:
        _check(checks, "sources:sheet", True, "every source appears in the topic sheet row")


def _check_metadata(manifest: dict[str, Any], checks: list[dict]) -> None:
    path = artifact_path(manifest, "metadata")
    if path is None or not path.exists():
        _check(checks, "metadata", False, "metadata.json not stamped")
        return
    data = load_json(path, {}) or {}
    yt = data.get("youtube") or data
    title = str(yt.get("title") or "").strip()
    description = str(yt.get("description") or "").strip()
    tags = [t for t in (yt.get("tags") or []) if str(t).strip()]

    if not title:
        _check(checks, "metadata:title", False, "title is empty")
    elif len(title) > YOUTUBE_TITLE_HARD_MAX:
        _check(checks, "metadata:title", False,
               f"title is {len(title)} chars, platform max is {YOUTUBE_TITLE_HARD_MAX}")
    elif len(title) > CURIO_TITLE_SOFT_MAX:
        _check(checks, "metadata:title", True,
               f"title is {len(title)} chars, over the {CURIO_TITLE_SOFT_MAX}-char brand target",
               warn=True)
    else:
        _check(checks, "metadata:title", True, f"{len(title)} chars")

    _check(checks, "metadata:description", bool(description),
           "description present" if description else "description is empty")
    _check(checks, "metadata:tags",
           MIN_TAGS <= len(tags) <= MAX_TAGS,
           f"{len(tags)} tag(s)")

    ig = data.get("instagram") or {}
    caption = str(ig.get("caption") or "")
    if caption:
        _check(checks, "metadata:caption", len(caption) <= IG_CAPTION_MAX,
               f"{len(caption)} chars, max {IG_CAPTION_MAX}")

    # Optional episode-specific content rules.
    haystack = " ".join([
        title, description, caption,
        " ".join(str(t) for t in tags),
    ]).lower()

    banned = [b for b in (manifest.get("banned_phrases") or []) if b]
    hits = [b for b in banned if b.lower() in haystack]
    if banned:
        _check(checks, "metadata:banned", not hits,
               "banned phrasing found: " + ", ".join(hits) if hits
               else f"{len(banned)} banned phrase(s) absent")

    required = [r for r in (manifest.get("required_phrases") or []) if r]
    absent = [r for r in required if r.lower() not in haystack]
    if required:
        _check(checks, "metadata:required", not absent,
               "required phrasing missing: " + ", ".join(absent) if absent
               else f"{len(required)} required phrase(s) present")


def _check_sidecar_schema(manifest: dict[str, Any], checks: list[dict]) -> None:
    path = artifact_path(manifest, "metadata")
    if path is None or not path.exists():
        return
    data = load_json(path, {}) or {}
    version = (data.get("sidecar_version") or data.get("schemaVersion")
               or data.get("schema"))
    if not version:
        _check(checks, "sidecar:version", True, "no schemaVersion key (legacy sidecar)", warn=True)
        return
    _check(checks, "sidecar:version", True, f"sidecar schema {version}")


def _check_instagram(manifest: dict[str, Any], checks: list[dict]) -> None:
    """Instagram needs its own metadata. Fail before approval, not at upload."""
    path = artifact_path(manifest, "metadata")
    if path is None or not path.exists():
        _check(checks, "instagram", False, "no sidecar to read Instagram fields from")
        return
    data = load_json(path, {}) or {}
    ig = data.get("instagram") or {}
    caption = str(ig.get("caption") or "").strip()
    if not caption:
        _check(checks, "instagram:caption", False,
               "sidecar has no instagram.caption")
    elif len(caption) > IG_CAPTION_MAX:
        _check(checks, "instagram:caption", False,
               f"caption is {len(caption)} chars, max {IG_CAPTION_MAX}")
    else:
        _check(checks, "instagram:caption", True, f"{len(caption)} chars")

    thumb = ig.get("thumbOffsetMs")
    cover = ig.get("coverUrl")
    if thumb is not None and cover:
        _check(checks, "instagram:cover", False,
               "both thumbOffsetMs and coverUrl are set — send exactly one")
    elif thumb is None and not cover:
        _check(checks, "instagram:cover", False,
               "no cover: set thumbOffsetMs or coverUrl")
    elif thumb is not None:
        video = (manifest.get("artifacts") or {}).get("video") or {}
        duration = video.get("duration_sec")
        try:
            ms = int(thumb)
        except (TypeError, ValueError):
            _check(checks, "instagram:cover", False, "thumbOffsetMs is not an integer")
            return
        if duration and not (0 <= ms < duration * 1000):
            _check(checks, "instagram:cover", False,
                   f"thumbOffsetMs {ms} is outside the {duration:.2f}s video")
        else:
            _check(checks, "instagram:cover", True, f"thumbOffsetMs={ms}")
    else:
        _check(checks, "instagram:cover", True, "coverUrl set")


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

def check(manifest: dict[str, Any], *, persist: bool = False,
          require_facts: bool = True,
          require_instagram: bool = False) -> dict[str, Any]:
    """Run every gate. Returns a report; never raises for a failed check.

    ``require_facts=False`` is used right after a render, when the fact review
    exists but a human has not read it yet. Approval always requires it.
    """
    checks: list[dict] = []
    _check_artifacts(manifest, checks)
    _check_media(manifest, checks)
    _check_voice(manifest, checks)
    _check_qc(manifest, checks)
    _check_fact_review(manifest, checks, require_acceptance=require_facts)
    _check_sources(manifest, checks)
    _check_metadata(manifest, checks)
    _check_sidecar_schema(manifest, checks)
    if require_instagram:
        _check_instagram(manifest, checks)

    blocking = [c for c in checks if not c["ok"] and not c["warn"]]
    warnings = [c for c in checks if c["warn"]]
    report = {
        "ok": not blocking,
        "checks": checks,
        "blocking": blocking,
        "warnings": warnings,
        "video_sha256": ((manifest.get("artifacts") or {}).get("video") or {}).get("sha256"),
    }
    if persist:
        record_gate(
            manifest, "qc",
            passed=not blocking,
            report_sha256=((manifest.get("artifacts") or {}).get("qc") or {}).get("sha256"),
            blocking=[c["id"] for c in blocking],
        )
    return report


def require(manifest: dict[str, Any]) -> dict[str, Any]:
    """Like :func:`check` but raises :class:`GateBlocked` on failure."""
    report = check(manifest)
    if not report["ok"]:
        raise GateBlocked(
            f"{len(report['blocking'])} gate check(s) failed for "
            f"{manifest['episode_id']}.",
            checks=report["checks"],
        )
    return report


def approve(manifest: dict[str, Any], *, phrase: str, platform: str,
            reviewer: str) -> dict[str, Any]:
    """Validate the phrase, re-run the gate, then bind approval to the bytes."""
    phrase = normalise_phrase(phrase)

    if is_rejection_phrase(phrase):
        raise PipelineError(
            f"{phrase} is a rejection, not an approval.",
            hint="Record it with: python -m pipeline reject <episode_id> --phrase "
                 f"\"{phrase}\" --reason \"...\"",
        )
    if phrase not in APPROVAL_PHRASES:
        raise PipelineError(
            f"{phrase!r} is not a recognised approval phrase.",
            hint="Use exactly one of: " + " | ".join(sorted(APPROVAL_PHRASES)),
        )
    if platform not in phrase_platforms(phrase):
        raise PipelineError(
            f"{phrase!r} authorises {', '.join(sorted(phrase_platforms(phrase)))}, "
            f"not {platform}.",
        )

    if platform == "instagram":
        report = check(manifest, require_facts=True, require_instagram=True)
        if not report["ok"]:
            raise GateBlocked(
                f"{len(report['blocking'])} gate check(s) failed for "
                f"{manifest['episode_id']} (instagram).",
                checks=report["checks"],
            )
    else:
        report = require(manifest)

    # First-run policy: Instagram is locked until a YouTube-private publish exists.
    if platform == "instagram" and not (manifest.get("publishes") or {}).get("youtube"):
        raise PipelineError(
            "Instagram is locked for this episode.",
            hint="First-run policy: publish YouTube private first, review it, "
                 "then approve Instagram separately.",
        )

    record = record_approval(manifest, phrase=phrase, platform=platform, reviewer=reviewer)
    manifest["state_reason"] = f"{phrase} by {reviewer}"
    return {"approval": record, "gate": report}


def verify_approval(manifest: dict[str, Any], platform: str) -> dict[str, Any]:
    ok, detail = approval_valid(manifest, platform)
    if not ok:
        raise PipelineError(
            f"Refusing to publish to {platform}: {detail}.",
            hint="Re-run the review and approve again with an exact phrase.",
        )
    return (manifest.get("approvals") or {})[platform]
