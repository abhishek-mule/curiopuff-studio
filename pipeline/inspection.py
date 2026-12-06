"""Read-only bootstrap inspection of an external render package.

This is the step *before* registration. It answers the questions that must be
answered before a topic-sheet row or an episode manifest can be created:

* what exactly is in the Drive folder?
* do all eight required artifacts download and hash correctly?
* what do the sidecar, timeline, provenance, clearance and asset documents
  actually contain?
* which source references already exist, and are they structurally usable?
* what voice did the external renderer declare?
* which Curio-owned review evidence is missing?

It deliberately creates no manifest, writes no topic-sheet row, appends no
ledger event, changes no production state, and never writes to Drive. The
only durable output is a sealed inspection report under ``state/inspect/``.
Downloaded bytes live in a temporary staging directory and are discarded.

The command must not become a second ingestion path. It does not approve,
publish, or treat Arena clearance as Curio QC or human fact review.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any

from . import ingest, sheet, voice
from .core import (
    INSPECT_DIR,
    PipelineError,
    load_json,
    now_iso,
    save_json,
    sha256_file,
    sha256_json,
)
from .drive import DriveClient, DriveFile

INSPECTION_SCHEMA = "curiopuff.inspection/1"

_EPISODE_RE = re.compile(r"^[a-z0-9][a-z0-9_]*$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")

#: Keys whose values are treated as existing source references. The walker
#: never invents a value: it only lifts strings that are already in the
#: document, preserving them byte-for-byte as JSON string values.
SOURCE_KEYS = frozenset({
    "source", "sources", "source_url", "source_urls", "sourceurl", "sourceurls",
    "references", "reference", "refs", "citations", "citation", "bibliography",
    "research", "research_sources", "researchsources", "links", "link",
    "urls", "url",
})

#: A source object often wraps the actual URL under one of these keys.
URL_MEMBER_KEYS = ("url", "href", "link", "source_url", "sourceUrl")

#: Curio-owned evidence that an external package cannot supply on its own.
CURIO_REVIEW_FILES = ("qc_report.json", "fact_review.json")


class InspectionError(PipelineError):
    """The package cannot be inspected safely."""


# --------------------------------------------------------------------------
# Plan: exact required roles, but extra files are reported, not fatal
# --------------------------------------------------------------------------

def plan_for_inspection(files: list[DriveFile], episode_id: str
                        ) -> tuple[dict[str, DriveFile], list[str]]:
    """Map the listing onto the eight required roles.

    Unlike production ingestion, an extra file is not fatal here: inspection
    must be able to report that e.g. ``qc_report.json`` is present. Missing,
    duplicated, or zero-byte required roles are still hard refusals.
    """
    wanted = ingest.expected_names(episode_id)
    by_name: dict[str, str] = {}
    for role, names in wanted.items():
        for name in names:
            by_name[name] = role

    chosen: dict[str, DriveFile] = {}
    duplicates: list[str] = []
    unexpected: list[str] = []
    for f in files:
        if not f.name or f.name in ingest.IGNORED_NAMES:
            continue
        role = by_name.get(f.name)
        if role is None:
            unexpected.append(f.name)
            continue
        if role in chosen:
            duplicates.append(f"{role}: {chosen[role].name!r} and {f.name!r}")
            continue
        chosen[role] = f

    missing = [role for role in ingest.REQUIRED_ROLES if role not in chosen]
    problems: list[str] = []
    if missing:
        problems.append("missing: " + ", ".join(missing))
    if duplicates:
        problems.append("duplicate roles: " + "; ".join(duplicates))
    if problems:
        raise InspectionError(
            f"{episode_id} package in Drive is not inspectable — "
            + " | ".join(problems),
            hint="Fix the Drive folder. Inspection never substitutes a file.",
        )

    empty = [f"{role} ({chosen[role].name})" for role in ingest.REQUIRED_ROLES
             if chosen[role].size == 0]
    if empty:
        raise InspectionError(
            "zero-byte artifacts in the package: " + ", ".join(empty),
            hint="A zero-byte file is a failed upload, not evidence.",
        )
    return chosen, sorted(unexpected)


# --------------------------------------------------------------------------
# Download + independent hashes
# --------------------------------------------------------------------------

def _md5_file(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _download_all(client: DriveClient, chosen: dict[str, DriveFile],
                  staging: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for role in ingest.REQUIRED_ROLES:
        dfile = chosen[role]
        dest = staging / dfile.name
        client.download(dfile.id, dest, expected_size=dfile.size)

        size = dest.stat().st_size
        if size == 0:
            raise InspectionError(
                f"{dfile.name}: downloaded an empty file.",
                hint="A zero-byte artifact is a failed upload, not evidence.",
            )
        if dfile.size is not None and size != dfile.size:
            raise InspectionError(
                f"{dfile.name}: downloaded {size} bytes, Drive says {dfile.size}.",
                hint="Incomplete transfer. Nothing was registered or stamped.",
            )

        sha = sha256_file(dest)
        md5 = _md5_file(dest)
        if dfile.md5 and str(dfile.md5).strip().lower() != md5:
            raise InspectionError(
                f"{dfile.name}: downloaded bytes have MD5 {md5}, but Drive "
                f"reports {dfile.md5}.",
                hint="The transfer is corrupt or the remote file changed. "
                     "Inspection refuses to describe bytes it cannot trust.",
            )
        items.append({
            "role": role,
            "drive_file_id": dfile.id,
            "name": dfile.name,
            "bytes": size,
            "drive_size": dfile.size,
            "sha256": sha,
            "md5": md5,
            "drive_md5": dfile.md5,
            "modified_time": dfile.modified,
        })
    return items


# --------------------------------------------------------------------------
# Document/schema inspection
# --------------------------------------------------------------------------

def describe_document(value: Any, *, depth: int = 0, max_depth: int = 3) -> dict[str, Any]:
    """Describe a JSON document's shape without copying its values.

    Key names and types are useful; string values are not, because they may
    contain credentials or unpublished claims. Source values are extracted
    separately and explicitly.
    """
    if isinstance(value, dict):
        out: dict[str, Any] = {
            "type": "object",
            "keys": sorted(str(k) for k in value),
            "key_count": len(value),
        }
        if depth < max_depth:
            out["properties"] = {
                str(k): describe_document(v, depth=depth + 1, max_depth=max_depth)
                for k, v in sorted(value.items(), key=lambda item: str(item[0]))
            }
        return out
    if isinstance(value, list):
        out = {"type": "array", "length": len(value)}
        if value and depth < max_depth:
            out["items"] = describe_document(value[0], depth=depth + 1,
                                             max_depth=max_depth)
        return out
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, (int, float)):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string", "length": len(value)}
    return {"type": type(value).__name__}


def _read_json_document(path: Path, role: str) -> tuple[dict[str, Any] | None, str | None]:
    try:
        data = load_json(path, None)
    except PipelineError as exc:
        return None, exc.message
    if not isinstance(data, dict):
        return None, f"{role} ({path.name}) is not a JSON object"
    return data, None


def _sidecar_version(sidecar: dict[str, Any]) -> Any:
    for key in ("sidecar_version", "schemaVersion", "schema"):
        value = sidecar.get(key)
        if value not in (None, ""):
            return value
    return None


def _normalise_version(value: Any) -> Any:
    if isinstance(value, (int, float)):
        return int(value)
    return str(value).strip()


# --------------------------------------------------------------------------
# Source extraction (existing values only)
# --------------------------------------------------------------------------

def _url_assessment(value: str) -> dict[str, Any]:
    parsed = urllib.parse.urlparse(value)
    host = parsed.hostname or ""
    valid = (
        parsed.scheme in ("http", "https")
        and bool(host)
        and not parsed.username
        and not parsed.password
        and not any(c.isspace() for c in value)
    )
    return {
        "valid": valid,
        "scheme": parsed.scheme or None,
        "host": host or None,
        "https": parsed.scheme == "https",
    }


def _source_entry(value: str, document: str, path: str) -> dict[str, Any]:
    entry = {
        "value": value,
        "document": document,
        "path": path,
        "origin": f"{document}:{path}",
    }
    entry.update(_url_assessment(value))
    return entry


def _collect_source_values(value: Any, document: str, path: str,
                           out: list[dict[str, Any]]) -> None:
    if isinstance(value, str):
        if value.strip():
            out.append(_source_entry(value, document, path))
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _collect_source_values(item, document, f"{path}[{index}]", out)
        return
    if isinstance(value, dict):
        for key in URL_MEMBER_KEYS:
            if key in value:
                _collect_source_values(value[key], document,
                                       f"{path}.{key}", out)
                return
        # A wrapper without a recognised URL member: keep walking its keys.
        _walk_sources(value, document, path, out)


def _walk_sources(node: Any, document: str, path: str,
                  out: list[dict[str, Any]]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            child = f"{path}.{key}"
            if str(key).lower() in SOURCE_KEYS:
                _collect_source_values(value, document, child, out)
            else:
                _walk_sources(value, document, child, out)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            _walk_sources(item, document, f"{path}[{index}]", out)


def _dedupe_sources(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate by exact value. The value itself is never rewritten."""
    ordered: list[dict[str, Any]] = []
    seen: dict[str, dict[str, Any]] = {}
    for entry in entries:
        key = entry["value"]
        if key in seen:
            seen[key]["origins"].append(entry["origin"])
            continue
        entry = dict(entry)
        entry["origins"] = [entry.pop("origin")]
        seen[key] = entry
        ordered.append(entry)
    return ordered


def _source_report(entries: list[dict[str, Any]]) -> dict[str, Any]:
    valid = [e for e in entries if e["valid"]]
    invalid = [e for e in entries if not e["valid"]]
    complete = bool(entries) and not invalid
    usable = bool(valid) and not invalid
    return {
        "count": len(entries),
        "valid_count": len(valid),
        "invalid_count": len(invalid),
        "complete": complete,
        "usable_for_registration": usable,
        # Offline structural checks cannot establish that a source supports a
        # claim. That is a human review decision, not a URL parser's.
        "credible": "not_verified",
        "credibility_note": (
            "Only URL structure was checked. Whether a cited source actually "
            "supports the episode's claims requires human review."
        ),
        "entries": entries,
    }


# --------------------------------------------------------------------------
# Voice, metadata, identity, review evidence
# --------------------------------------------------------------------------

def _voice_report(narration_path: Path, narration_doc: dict[str, Any] | None,
                  sidecar: dict[str, Any]) -> dict[str, Any]:
    record: dict[str, Any] | None = None
    error: str | None = None
    try:
        record = voice.read_declared(narration_path)
    except PipelineError as exc:
        error = exc.message

    policy = voice.assess(record) if record else {
        "ok": False,
        "engine": None,
        "voice": None,
        "license": None,
        "blocking": [error or "no declared voice record"],
        "warnings": [],
    }

    mismatches: list[str] = []
    sidecar_voice = sidecar.get("voice")
    if record and isinstance(sidecar_voice, dict):
        for field in voice.DECLARED_FIELDS:
            claimed = sidecar_voice.get(field)
            if not claimed:
                continue
            left = str(claimed).strip().lower()
            right = str(record.get(field) or "").strip().lower()
            if left != right:
                mismatches.append(
                    f"{field}: sidecar {claimed!r} vs provenance {record.get(field)!r}"
                )

    return {
        "provenance": "declared",
        "audited": False,
        "schema": describe_document(narration_doc) if narration_doc else None,
        "declared": {
            key: record.get(key)
            for key in ("engine", "model", "voice", "license")
        } if record else None,
        "policy": {
            "ok": bool(policy.get("ok")),
            "engine": policy.get("engine"),
            "voice": policy.get("voice"),
            "license": policy.get("license"),
            "blocking": policy.get("blocking") or [],
            "warnings": policy.get("warnings") or [],
        },
        "sidecar_matches": not mismatches if isinstance(sidecar_voice, dict) else None,
        "mismatches": mismatches,
        "error": error,
        "warning": (
            "Declared by the external renderer; Curio did not run this "
            "narration. This must be shown as an unsuppressible warning."
        ),
    }


def _metadata(sidecar: dict[str, Any]) -> dict[str, Any]:
    yt = sidecar.get("youtube") if isinstance(sidecar.get("youtube"), dict) else {}
    title = yt.get("title") if isinstance(yt.get("title"), str) else ""
    description = yt.get("description") if isinstance(yt.get("description"), str) else ""
    raw_tags = yt.get("tags")
    tags = [str(t).strip() for t in raw_tags if str(t).strip()] \
        if isinstance(raw_tags, list) else []
    title = title.strip()
    description = description.strip()
    ok = bool(title and description and tags and len(title) <= 100)
    return {
        "ok": ok,
        "title": title,
        "title_length": len(title),
        "description_present": bool(description),
        "tags": tags,
        "tag_count": len(tags),
        "max_title_chars": 100,
    }


def _identity(episode_id: str, sidecar: dict[str, Any],
              docs: dict[str, dict[str, Any] | None]) -> dict[str, Any]:
    declared = sidecar.get("episode_id") or sidecar.get("episodeId")
    problems: list[str] = []
    if not declared:
        problems.append("sidecar does not declare an episode_id")
    elif str(declared).strip() != episode_id:
        problems.append(f"sidecar declares {declared!r}, expected {episode_id!r}")

    for name, doc in docs.items():
        if name == "sidecar" or not doc:
            continue
        for key in ("episode_id", "episodeId"):
            value = doc.get(key)
            if value and str(value).strip() != episode_id:
                problems.append(f"{name} declares {value!r}, expected {episode_id!r}")
    return {"ok": not problems, "declared": declared, "problems": problems}


def _curio_review(names: set[str]) -> dict[str, Any]:
    qc = "qc_report.json" in names
    facts = "fact_review.json" in names
    missing = [name for name, present in
               zip(CURIO_REVIEW_FILES, (qc, facts)) if not present]
    return {
        "qc_report_present": qc,
        "fact_review_present": facts,
        "arena_clearance_is_not_qc": True,
        "required_before_approval": list(CURIO_REVIEW_FILES),
        "missing": missing,
        "present_but_not_downloaded": [n for n in CURIO_REVIEW_FILES if n in names],
        "detail": (
            "Arena clearance is not a Curio QC report and not a human fact "
            "review. Both Curio-owned documents are required before approval."
        ),
    }


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

def _seal(report: dict[str, Any]) -> dict[str, Any]:
    body = {k: v for k, v in report.items() if k != "report_sha256"}
    body["report_sha256"] = sha256_json(body)
    return body


def verify_report(path: Path) -> dict[str, Any]:
    """Recompute a report's seal. A changed report is a changed finding."""
    data = load_json(path, None)
    if not isinstance(data, dict):
        return {"ok": False, "detail": f"{path} is not a JSON object"}
    recorded = data.get("report_sha256")
    body = {k: v for k, v in data.items() if k != "report_sha256"}
    actual = sha256_json(body)
    return {
        "ok": bool(recorded) and recorded == actual,
        "recorded": recorded,
        "actual": actual,
    }


def _report_path(episode_id: str, at: str, video_sha: str) -> Path:
    stamp = at.replace(":", "").replace("-", "")
    return INSPECT_DIR / episode_id / f"inspection-{stamp}-{video_sha[:12]}.json"


def _proposed_row(episode_id: str, folder_id: str, report_path: Path,
                  sidecar: dict[str, Any], metadata: dict[str, Any],
                  sources: list[dict[str, Any]]) -> tuple[dict[str, Any] | None,
                                                            list[str]]:
    blockers: list[str] = []
    topic = sidecar.get("topic")
    topic = topic.strip() if isinstance(topic, str) else ""
    if not topic:
        blockers.append(
            "sidecar does not declare a topic; a sheet row needs a "
            "human-authored topic, not a title reinterpreted as one"
        )

    raw_points = sidecar.get("key_points") or sidecar.get("keyPoints")
    key_points = [str(p).strip() for p in raw_points if str(p).strip()] \
        if isinstance(raw_points, list) else []
    if not key_points:
        blockers.append("sidecar does not declare key_points")

    valid_sources = [s["value"] for s in sources if s["valid"]]
    if not valid_sources:
        blockers.append("no structurally valid source reference was found")

    if blockers:
        return None, blockers

    return {
        "episode_id": episode_id,
        "topic": topic,
        "working_title": metadata["title"],
        "key_points": "\n".join(key_points),
        "sources": "\n".join(valid_sources),
        "status": sheet.OUT_OF_BAND,
        "priority": 99,
        "notes": (
            f"External render inspected from Drive folder {folder_id}; "
            f"report {report_path}. Not produced locally."
        ),
    }, []


def run(*, folder_id: str, episode_id: str, expect_sha256: str | None = None,
        client: DriveClient | None = None) -> dict[str, Any]:
    """Inspect a Drive package without registering, approving or publishing."""
    episode_id = str(episode_id or "").strip()
    if not _EPISODE_RE.fullmatch(episode_id):
        raise InspectionError(
            f"Invalid episode_id {episode_id!r}.",
            hint="Use lowercase letters, digits and underscores; the id is "
                 "used for exact package filenames and staging paths.",
        )

    expected: str | None = None
    if expect_sha256 is not None:
        expected = str(expect_sha256).strip().lower()
        if not _SHA_RE.fullmatch(expected):
            raise InspectionError(
                "--expect-sha256 must be 64 hexadecimal characters.",
                hint="Pass the approved MP4 hash, or omit the flag and rely on "
                     "the sidecar's own declared hash.",
            )

    client = client or DriveClient()
    files = client.list_folder(folder_id)
    chosen, unexpected = plan_for_inspection(files, episode_id)

    at = now_iso()
    episode_dir = INSPECT_DIR / episode_id
    episode_dir.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=episode_dir))

    try:
        items = _download_all(client, chosen, staging)
        by_role = {item["role"]: item for item in items}
        video_sha = by_role["video"]["sha256"]
        cover_sha = by_role["cover"]["sha256"]

        verification: dict[str, Any] = {
            "sha256_recomputed_for_all": len(items) == len(ingest.REQUIRED_ROLES),
            "expected_video_sha256": expected,
            "video_matches_expected": (video_sha == expected
                                       if expected is not None else None),
        }
        if expected is not None and video_sha != expected:
            raise InspectionError(
                f"the downloaded MP4 hashes to {video_sha} but the approved "
                f"render is {expected}.",
                hint="This is not the approved episode. Nothing was registered "
                     "or stamped.",
            )

        docs: dict[str, dict[str, Any] | None] = {}
        parse_errors: dict[str, str] = {}
        for role in ("sidecar", "timeline", "narration", "assets", "clearance"):
            data, error = _read_json_document(staging / chosen[role].name, role)
            docs[role] = data
            if error:
                parse_errors[role] = error

        sidecar = docs["sidecar"] or {}
        identity = _identity(episode_id, sidecar, docs)
        metadata = _metadata(sidecar)

        # Cross-check declared hashes against the bytes we recomputed. A
        # contradiction is an integrity failure, not a finding to average out.
        declared_video = (sidecar.get("content_hash") or sidecar.get("sha256")
                          or sidecar.get("video_sha256"))
        if declared_video and str(declared_video).strip().lower() != video_sha:
            raise InspectionError(
                f"the sidecar claims video hash {str(declared_video)[:16]}… but "
                f"the downloaded bytes hash to {video_sha[:16]}…",
                hint="The transfer is corrupt or the sidecar belongs to another "
                     "render. Inspection refuses to describe it.",
            )
        declared_cover = sidecar.get("cover_sha256") or sidecar.get("cover_hash")
        cover_block = sidecar.get("cover")
        if not declared_cover and isinstance(cover_block, dict):
            declared_cover = cover_block.get("sha256") or cover_block.get("content_hash")
        if declared_cover and str(declared_cover).strip().lower() != cover_sha:
            raise InspectionError(
                f"the sidecar claims cover hash {str(declared_cover)[:16]}… but "
                f"the downloaded cover hashes to {cover_sha[:16]}…",
                hint="The transfer is corrupt or the sidecar belongs to another "
                     "render. Inspection refuses to describe it.",
            )
        verification.update({
            "sidecar_video_sha256": declared_video,
            "sidecar_cover_sha256": declared_cover,
            "video_declared_matches": (
                str(declared_video).strip().lower() == video_sha
                if declared_video else None
            ),
            "cover_declared_matches": (
                str(declared_cover).strip().lower() == cover_sha
                if declared_cover else None
            ),
            "drive_md5_checked": sum(1 for i in items if i["drive_md5"]),
        })

        # Source references: lift existing values only.
        lifted: list[dict[str, Any]] = []
        for role, doc in docs.items():
            if doc:
                _walk_sources(doc, role, "$", lifted)
        source_report = _source_report(_dedupe_sources(lifted))

        narration_path = staging / chosen["narration"].name
        voice_report = _voice_report(narration_path, docs["narration"], sidecar)

        version = _sidecar_version(sidecar)
        supported_versions = {_normalise_version(v)
                              for v in ingest.SUPPORTED_SIDECAR_VERSIONS}
        schemas = {
            role: describe_document(doc) if doc is not None else None
            for role, doc in docs.items()
        }
        clearance = docs["clearance"] or {}
        names = {f.name for f in files}
        curio_review = _curio_review(names)

        registration_ok = bool(
            identity["ok"]
            and metadata["ok"]
            and source_report["usable_for_registration"]
            and voice_report["policy"]["ok"]
            and not parse_errors
        )

        report_path = _report_path(episode_id, at, video_sha)
        proposed, row_blockers = _proposed_row(
            episode_id, folder_id, report_path, sidecar, metadata,
            source_report["entries"],
        )

        findings: list[dict[str, Any]] = []
        findings.append({
            "id": "package.required_roles",
            "ok": True,
            "detail": f"{len(chosen)}/{len(ingest.REQUIRED_ROLES)} required "
                      f"roles present; {len(unexpected)} extra file(s)",
            "blocks_registration": False,
        })
        findings.append({
            "id": "integrity.sha256",
            "ok": verification["sha256_recomputed_for_all"],
            "detail": "SHA-256 recomputed independently for every downloaded file",
            "blocks_registration": False,
        })
        findings.append({
            "id": "identity",
            "ok": identity["ok"],
            "detail": "; ".join(identity["problems"]) or "episode id agrees",
            "blocks_registration": not identity["ok"],
        })
        findings.append({
            "id": "metadata",
            "ok": metadata["ok"],
            "detail": (f"title {metadata['title_length']}/100 chars, "
                       f"{metadata['tag_count']} tag(s)"
                       if metadata["ok"] else
                       "sidecar youtube title/description/tags are incomplete"),
            "blocks_registration": not metadata["ok"],
        })
        findings.append({
            "id": "sources",
            "ok": source_report["usable_for_registration"],
            "detail": (f"{source_report['valid_count']} valid, "
                       f"{source_report['invalid_count']} invalid "
                       f"of {source_report['count']} extracted reference(s)"),
            "blocks_registration": not source_report["usable_for_registration"],
        })
        findings.append({
            "id": "voice",
            "ok": voice_report["policy"]["ok"] and not voice_report["mismatches"],
            "detail": (voice_report["policy"]["blocking"][0]
                       if voice_report["policy"]["blocking"]
                       else "declared voice is allowed by policy — still not audited"),
            "blocks_registration": not (voice_report["policy"]["ok"]
                                        and not voice_report["mismatches"]),
        })
        findings.append({
            "id": "review.qc",
            "ok": curio_review["qc_report_present"],
            "detail": ("qc_report.json present in the folder"
                       if curio_review["qc_report_present"]
                       else "Curio QC report missing; Arena clearance is not QC"),
            "blocks_registration": False,
            "blocks_approval": not curio_review["qc_report_present"],
        })
        findings.append({
            "id": "review.facts",
            "ok": curio_review["fact_review_present"],
            "detail": ("fact_review.json present in the folder"
                       if curio_review["fact_review_present"]
                       else "human fact review missing"),
            "blocks_registration": False,
            "blocks_approval": not curio_review["fact_review_present"],
        })
        if unexpected:
            findings.append({
                "id": "package.unexpected",
                "ok": False,
                "detail": "unexpected file(s): " + ", ".join(unexpected),
                "blocks_registration": False,
                "blocks_ingestion": True,
            })
        for role, error in parse_errors.items():
            findings.append({
                "id": f"parse.{role}",
                "ok": False,
                "detail": error,
                "blocks_registration": True,
            })

        report: dict[str, Any] = {
            "schema": INSPECTION_SCHEMA,
            "episode_id": episode_id,
            "folder_id": folder_id,
            "at": at,
            "mode": "inspection_only",
            "report_path": str(report_path),
            "mutates": {
                "manifest": False,
                "topic_sheet": False,
                "ledger": False,
                "production_state": False,
                "drive": False,
                "downloaded_evidence": False,
            },
            "status": "ready_for_registration" if registration_ok else "blocked",
            "registration_eligible": registration_ok,
            "ingestion_ready": registration_ok and not unexpected,
            "approval_ready": False,
            "folder": {
                "file_count": len(files),
                "unexpected": unexpected,
                "files": [
                    {
                        "name": f.name,
                        "drive_file_id": f.id,
                        "bytes": f.size,
                        "md5": f.md5,
                        "modified_time": f.modified,
                    }
                    for f in files
                ],
            },
            "artifacts": items,
            "hashes": {item["role"]: item["sha256"] for item in items},
            "video_sha256": video_sha,
            "cover_sha256": cover_sha,
            "verification": verification,
            "sidecar": {
                "version": version,
                "supported_version": (
                    _normalise_version(version) in supported_versions
                    if version is not None else False
                ),
                "keys": sorted(sidecar) if sidecar else [],
            },
            "schemas": schemas,
            "parse_errors": parse_errors,
            "identity": identity,
            "metadata": metadata,
            "sources": source_report,
            "voice": voice_report,
            "arena_clearance": {
                "status": clearance.get("status"),
                "counts_as_curio_qc": False,
                "counts_as_human_fact_review": False,
            },
            "curio_review": curio_review,
            "findings": findings,
            "proposed_sheet_row": proposed,
            "registration_blockers": row_blockers,
            "human_review_required": [
                "confirm each source actually supports the claims it is cited for",
                "confirm the episode topic and key points for the sheet row",
                "produce or supply a Curio QC report",
                "complete a human fact review",
            ],
        }
        report = _seal(report)
        save_json(report_path, report)
        return report
    finally:
        shutil.rmtree(staging, ignore_errors=True)
