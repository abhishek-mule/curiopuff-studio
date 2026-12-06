"""The Episode Manifest — one document per episode, the single source of truth.

``episodes/<episode_id>/episode.json`` holds the topic, the artifact hashes,
the gate results, the approvals and the publish receipts *in the same
document*. That co-location is the whole design:

    an approval is bound to ``artifacts.video.sha256``

so re-rendering one frame invalidates every approval automatically. There is
no boolean anywhere that means "approved" independent of the bytes.

Everything else — the topic sheet status, ``state.json``, the ledger, CLI
output — is a projection produced from this file.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from . import states
from .core import (
    EPISODES_DIR,
    PipelineError,
    assert_not_frozen,
    load_json,
    now_iso,
    save_json,
    sha256_file,
    sha256_json,
    slugify,
)

SCHEMA = "curiopuff.episode/2"

APPROVAL_PHRASES: dict[str, set[str]] = {
    "APPROVE YOUTUBE PRIVATE": {"youtube"},
    "APPROVE INSTAGRAM": {"instagram"},
    "APPROVE BOTH": {"youtube", "instagram"},
}
REJECTION_PHRASES = {"REJECT", "REVISE"}


# --------------------------------------------------------------------------
# Locations
# --------------------------------------------------------------------------

def episode_dir(episode_id: str) -> Path:
    return EPISODES_DIR / episode_id


def manifest_path(episode_id: str) -> Path:
    return episode_dir(episode_id) / "episode.json"


def state_path(episode_id: str) -> Path:
    """Legacy projection kept for the .opencode commands and Arena tooling."""
    return episode_dir(episode_id) / "state.json"


# --------------------------------------------------------------------------
# Load / save
# --------------------------------------------------------------------------

def load(episode_id: str) -> dict[str, Any]:
    path = manifest_path(episode_id)
    if not path.exists():
        raise PipelineError(
            f"No manifest for {episode_id!r} at {path.relative_to(EPISODES_DIR.parent)}.",
            hint=f"Create one with: python -m pipeline init {episode_id}",
        )
    data = load_json(path)
    if not isinstance(data, dict):
        raise PipelineError(f"{path} is not a JSON object.")
    _validate_shape(data, path)
    return data


def save(manifest: dict[str, Any]) -> Path:
    episode_id = manifest["episode_id"]
    assert_not_frozen(episode_id, action="write the manifest for")
    manifest["updated_at"] = now_iso()
    path = manifest_path(episode_id)
    save_json(path, manifest)
    write_state_projection(manifest)
    return path


def _validate_shape(data: dict[str, Any], path: Path) -> None:
    for key in ("schema", "episode_id", "state"):
        if key not in data:
            raise PipelineError(
                f"{path.name} is missing required key {key!r}.",
                hint="Restore the manifest from git; do not hand-edit around missing keys.",
            )
    if data.get("schema") != SCHEMA:
        raise PipelineError(
            f"{path.name} has schema {data.get('schema')!r}, expected {SCHEMA!r}.",
            hint="Older manifests need migrating; run `python -m pipeline migrate`.",
        )
    if data["state"] not in states.ALL_STATES:
        raise PipelineError(f"{path.name} has unknown state {data['state']!r}.")


# --------------------------------------------------------------------------
# Construction
# --------------------------------------------------------------------------

def new(episode_id: str, *, topic: str, working_title: str,
        sources: list[str], key_points: list[str] | None = None,
        duration_target: str = "25-45s") -> dict[str, Any]:
    if not episode_id or "/" in episode_id or " " in episode_id:
        raise PipelineError(
            f"Invalid episode_id {episode_id!r}: use lowercase letters, digits and underscores."
        )
    return {
        "schema": SCHEMA,
        "episode_id": episode_id,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "topic": topic.strip(),
        "working_title": working_title.strip(),
        "key_points": list(key_points or []),
        "sources": [s.strip() for s in sources if s and s.strip()],
        "duration_target": duration_target,
        "state": states.PLANNED,
        "state_reason": None,
        "resume_state": None,
        "studio": {
            "root": None,
            "project": None,
            "planner": None,
            "pipeline_report": None,
        },
        "artifacts": {},
        "gates": {
            "qc": {"passed": False, "at": None, "report_sha256": None},
            "voice": {"passed": False, "at": None, "engine": None,
                      "voice": None, "license": None, "record_sha256": None},
            "fact_review": {"passed": False, "at": None, "claims_sha256": None,
                            "reviewer": None},
            "human_review": {"passed": False, "at": None},
        },
        "approvals": {"youtube": None, "instagram": None},
        "publishes": {"youtube": None, "instagram": None},
        "history": [{"at": now_iso(), "from": None, "to": states.PLANNED,
                     "reason": "manifest created"}],
    }


def suggested_project_dir(topic: str, *, day: str) -> str:
    from .core import today

    return f"projects/{day or today()}_{slugify(topic)}"


# --------------------------------------------------------------------------
# Artifacts
# --------------------------------------------------------------------------

ARTIFACT_KINDS = (
    "video", "cover", "metadata", "qc", "fact_review", "script",
    # Ingested evidence package (Arena -> Drive).
    "sidecar", "timeline", "narration", "assets", "clearance", "master_audio",
    "render_report", "return_manifest",
    # The report this pipeline wrote when it accepted the package.
    "ingest_report",
)

#: The complete evidence package an approval is bound to. Order is fixed so
#: the evidence hash is deterministic across machines and Python versions.
#: ``ingest_report`` is last because it describes the files before it.
EVIDENCE_ROLES = (
    "video", "cover", "sidecar", "metadata", "timeline",
    "narration", "assets", "clearance", "master_audio",
    "render_report", "return_manifest",
    "qc", "fact_review", "script", "ingest_report",
)


def stamp_artifact(manifest: dict[str, Any], kind: str, path: Path,
                   *, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Record a file's identity. The hash is the artifact's identity."""
    if not path.exists():
        raise PipelineError(f"Cannot stamp missing artifact {kind}: {path}")
    entry: dict[str, Any] = {
        "path": str(path.resolve()),
        "sha256": sha256_file(path),
        "bytes": path.stat().st_size,
        "stamped_at": now_iso(),
    }
    if extra:
        entry.update(extra)
    manifest.setdefault("artifacts", {})[kind] = entry
    return entry


def artifact_path(manifest: dict[str, Any], kind: str) -> Path | None:
    entry = (manifest.get("artifacts") or {}).get(kind)
    if not entry or not entry.get("path"):
        return None
    return Path(entry["path"])


def video_sha(manifest: dict[str, Any]) -> str:
    entry = (manifest.get("artifacts") or {}).get("video") or {}
    sha = entry.get("sha256")
    if not sha:
        raise PipelineError(
            f"Episode {manifest.get('episode_id')} has no stamped video.",
            hint="Nothing can be approved or published before a render is recorded.",
        )
    return sha


def evidence_sha(manifest: dict[str, Any], *, prefer_disk: bool = True) -> str:
    """Deterministic hash of the whole stamped evidence package.

    An approval used to bind to ``artifacts.video.sha256`` alone. That left
    the cover, the publish sidecar, the timeline and the narration provenance
    free to change underneath an approval. This covers every stamped role.

    ``prefer_disk`` re-hashes the files that still exist, so replacing a byte
    on disk invalidates the binding even if the manifest was not re-stamped.
    Roles whose file is gone fall back to the recorded hash; the gate's own
    artifact check is what reports the missing file.
    """
    artifacts = manifest.get("artifacts") or {}
    roles: dict[str, str] = {}
    for role in EVIDENCE_ROLES:
        entry = artifacts.get(role)
        if not entry:
            continue
        sha = entry.get("sha256")
        if not sha:
            raise PipelineError(
                f"artifact {role!r} has no sha256 to bind an approval to.",
                hint="Re-ingest or re-render; never hand-edit a hash.",
            )
        path = entry.get("path")
        if prefer_disk and path and Path(path).exists():
            sha = sha256_file(Path(path))
        roles[role] = sha
    if not roles:
        raise PipelineError(
            f"Episode {manifest.get('episode_id')} has no evidence artifacts.",
            hint="Nothing can be approved before a package is stamped.",
        )
    return sha256_json({"episode_id": manifest["episode_id"], "roles": roles})


# --------------------------------------------------------------------------
# Gates
# --------------------------------------------------------------------------

def record_gate(manifest: dict[str, Any], name: str, *,
                passed: bool, **details: Any) -> dict[str, Any]:
    gate = manifest.setdefault("gates", {}).setdefault(name, {})
    gate.update({"passed": bool(passed), "at": now_iso(), **details})
    return gate


def gate_passed(manifest: dict[str, Any], name: str) -> bool:
    return bool((manifest.get("gates") or {}).get(name, {}).get("passed"))


# --------------------------------------------------------------------------
# Approvals
# --------------------------------------------------------------------------

def normalise_phrase(phrase: str) -> str:
    return " ".join((phrase or "").strip().upper().split())


def phrase_platforms(phrase: str) -> set[str]:
    return APPROVAL_PHRASES.get(normalise_phrase(phrase), set())


def is_rejection_phrase(phrase: str) -> bool:
    return normalise_phrase(phrase) in REJECTION_PHRASES


def record_approval(manifest: dict[str, Any], *, phrase: str, platform: str,
                    reviewer: str) -> dict[str, Any]:
    """Bind an approval to the current video hash. Never overwrites silently."""
    assert_not_frozen(manifest.get("episode_id", ""), action="approve")
    allowed = phrase_platforms(phrase)
    if platform not in allowed:
        raise PipelineError(
            f"The phrase {phrase!r} does not authorise {platform!r}.",
            hint="Use one of: " + " | ".join(sorted(APPROVAL_PHRASES)),
        )
    sha = video_sha(manifest)
    existing = manifest.setdefault("approvals", {}).get(platform)
    if existing and existing.get("content_sha256") == sha:
        raise PipelineError(
            f"{platform} is already approved for this exact render "
            f"({sha[:12]}…) at {existing.get('at')}. Nothing to change."
        )
    artifacts = manifest.get("artifacts") or {}
    studio = manifest.get("studio") or {}
    record = {
        "phrase": normalise_phrase(phrase),
        "platform": platform,
        "at": now_iso(),
        "content_sha256": sha,
        # The whole package, not just the MP4. Recomputed from disk.
        "evidence_sha256": evidence_sha(manifest),
        "reviewer": reviewer or "operator",
        "privacy": "private" if platform == "youtube" else None,
        "metadata_sha256": (artifacts.get("metadata") or {}).get("sha256"),
        "claims_sha256": (manifest.get("gates", {}).get("fact_review") or {}).get("claims_sha256"),
        "ingest_report_sha256": (artifacts.get("ingest_report") or {}).get("sha256"),
        # A declared narrator is visibly weaker than an audited one. Recording
        # it on the approval means the distinction survives in the audit trail.
        "voice_provenance": studio.get("voice_provenance") or "audited",
        "voice_sha256": (artifacts.get("narration") or {}).get("sha256"),
    }
    manifest["approvals"][platform] = record
    record_gate(manifest, "human_review", passed=True)
    return record


def approval_valid(manifest: dict[str, Any], platform: str) -> tuple[bool, str]:
    """An approval is valid only if it is bound to the bytes on disk now."""
    record = (manifest.get("approvals") or {}).get(platform)
    if not record:
        return False, f"no {platform} approval on record"
    try:
        current = video_sha(manifest)
    except PipelineError as exc:
        return False, str(exc)
    if record.get("content_sha256") != current:
        return False, (
            f"{platform} approval is bound to {str(record.get('content_sha256'))[:12]}… "
            f"but the manifest now holds {current[:12]}… — the render changed, "
            "so the approval is void."
        )
    meta_now = ((manifest.get("artifacts") or {}).get("metadata") or {}).get("sha256")
    if record.get("metadata_sha256") and meta_now and record["metadata_sha256"] != meta_now:
        return False, (
            f"{platform} approval was given for different metadata "
            "(title/description/tags changed) — approval is void."
        )
    if record.get("evidence_sha256"):
        try:
            evidence_now = evidence_sha(manifest)
        except PipelineError as exc:
            return False, str(exc)
        if evidence_now != record["evidence_sha256"]:
            return False, (
                f"{platform} approval is bound to a different evidence package "
                f"({str(record['evidence_sha256'])[:12]}… vs {evidence_now[:12]}…) — "
                "a cover, sidecar, timeline or provenance file changed, so the "
                "approval is void."
            )
    return True, "bound to the current render"


def clear_approvals(manifest: dict[str, Any], reason: str) -> None:
    assert_not_frozen(manifest.get("episode_id", ""), action="clear approvals for")
    for platform in list((manifest.get("approvals") or {})):
        if manifest["approvals"].get(platform):
            manifest["approvals"][platform] = None
            manifest.setdefault("history", []).append(
                {"at": now_iso(), "from": "approved", "to": "approval_cleared", "reason": reason}
            )
    record_gate(manifest, "human_review", passed=False)


# --------------------------------------------------------------------------
# Legacy projection
# --------------------------------------------------------------------------

def write_state_projection(manifest: dict[str, Any]) -> None:
    """Emit ``state.json`` from the manifest.

    The projection exists only so older tooling (and Arena's handoff reader)
    can keep reading a familiar file. It is never an input: nothing in this
    package reads it back.
    """
    assert_not_frozen(manifest.get("episode_id", ""), action="write the projection for")
    artifacts = manifest.get("artifacts") or {}

    def art(kind: str) -> dict[str, Any]:
        entry = artifacts.get(kind) or {}
        return {
            "path": entry.get("path"),
            "sha256": entry.get("sha256"),
            "bytes": entry.get("bytes"),
        }

    approval = next(
        (a for a in (manifest.get("approvals") or {}).values() if a), None
    )
    projection = {
        "_generated_by": "pipeline/manifest.py — do not edit, edit episode.json",
        "episode_id": manifest["episode_id"],
        "status": manifest["state"],
        "updated_at": manifest.get("updated_at"),
        "brief": f"episodes/{manifest['episode_id']}/brief.md",
        "arena": {
            "handoff_sent_at": (manifest.get("history") or [{}])[0].get("at"),
            "manifest": None,
        },
        "artifacts": {
            "video": art("video"),
            "cover": art("cover"),
            "sidecar": art("metadata"),
        },
        "validation": {
            "dry_run_passed": gate_passed(manifest, "qc"),
            "dry_run_at": (manifest.get("gates", {}).get("qc") or {}).get("at"),
            "errors": list(manifest.get("state_reason") or [])
            if isinstance(manifest.get("state_reason"), list) else [],
        },
        "approval": {
            "phrase": (approval or {}).get("phrase"),
            "at": (approval or {}).get("at"),
            "hashes_bound_to": (approval or {}).get("content_sha256"),
        },
        "publish": {
            "youtube": _publish_projection(manifest, "youtube"),
            "instagram": _publish_projection(manifest, "instagram"),
        },
        "errors": [],
    }
    save_json(state_path(manifest["episode_id"]), projection)


def _publish_projection(manifest: dict[str, Any], platform: str) -> dict[str, Any]:
    rec = (manifest.get("publishes") or {}).get(platform) or {}
    if platform == "youtube":
        return {
            "video_id": rec.get("video_id"),
            "studio_url": rec.get("studio_url"),
            "privacy": rec.get("privacy"),
            "at": rec.get("at"),
        }
    return {
        "container_id": rec.get("container_id"),
        "creation_id": rec.get("creation_id"),
        "media_id": rec.get("media_id"),
        "permalink": rec.get("permalink"),
        "state": rec.get("state"),
        "at": rec.get("at"),
    }


# --------------------------------------------------------------------------
# Fingerprints (used by the ledger)
# --------------------------------------------------------------------------

def fingerprint(manifest: dict[str, Any]) -> str:
    """Hash of the decision-relevant parts of the manifest."""
    relevant = {
        "episode_id": manifest.get("episode_id"),
        "state": manifest.get("state"),
        "video": (manifest.get("artifacts") or {}).get("video", {}).get("sha256"),
        "metadata": (manifest.get("artifacts") or {}).get("metadata", {}).get("sha256"),
        "sources": manifest.get("sources"),
        "title": manifest.get("working_title"),
    }
    return sha256_json(relevant)
