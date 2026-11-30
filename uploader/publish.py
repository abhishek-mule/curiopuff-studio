#!/usr/bin/env python3
"""CurioPuff Studio local uploader.

Validation, approval gate, and publishing for one episode.

  # 1. validate only — zero network calls
  python3 uploader/publish.py <episode_id> --dry-run

  # 2. publish after an exact approval phrase (interactive PUBLISH confirm)
  python3 uploader/publish.py <episode_id> --destination youtube \
      --approval "APPROVE YOUTUBE PRIVATE"

  # 3. Instagram, resuming an existing container
  python3 uploader/publish.py <episode_id> --destination instagram \
      --approval "APPROVE INSTAGRAM"

Safety rules (enforced here, not just by convention):
  * --dry-run performs no network calls at all.
  * A real publish requires an exact approval phrase and a typed "PUBLISH".
  * YouTube privacy is always "private" here; public needs a separate tool run.
  * A duplicate publication is blocked unless --force AND --force-reason.
  * Instagram container state is preserved; the MP4 is never re-uploaded
    while a valid container exists (use --fresh-ig-container to override).
  * Credentials live in ~/.config/curiopuff/ with 0600 perms and are never
    printed, logged, or sent anywhere but Google / Meta.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

REPO = Path(__file__).resolve().parent.parent
RENDERS_DIR = Path(os.environ.get("CURIOPUFF_RENDERS", "~/CurioPuff/renders")).expanduser()
EPISODES_DIR = REPO / "episodes"
TOPICS_XLSX = REPO / "topics" / "topics.xlsx"
PUBLISHED_LOG = Path(__file__).resolve().parent / "published_log.json"
CRED_DIR = Path(os.environ.get("CURIOPUFF_CRED_DIR", "~/.config/curiopuff")).expanduser()

YOUTUBE_CLIENT_SECRET = CRED_DIR / "youtube_client_secret.json"
YOUTUBE_TOKEN = CRED_DIR / "youtube_token.json"
META_ENV = CRED_DIR / "meta.env"

YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"

# Editorial window (CurioPuff format choice, not a platform limit).
MIN_DURATION_SEC = float(os.environ.get("CURIOPUFF_MIN_SEC", "3"))
MAX_DURATION_SEC = float(os.environ.get("CURIOPUFF_MAX_SEC", "60"))
EXPECTED_WIDTH = 1080
EXPECTED_HEIGHT = 1920
EXPECTED_VIDEO_CODEC = "h264"
EXPECTED_AUDIO_CODEC = "aac"
YOUTUBE_TITLE_MAX = 100          # platform hard limit
CURIO_TITLE_MAX = 70             # CurioPuff style-bible limit
IG_CAPTION_MAX = 2200
IG_HASHTAG_MAX = 30

APPROVALS = {
    "APPROVE YOUTUBE PRIVATE": {"youtube"},
    "APPROVE INSTAGRAM": {"instagram"},
    "APPROVE BOTH": {"youtube", "instagram"},
}
REJECTIONS = {"REJECT", "REVISE"}

IG_CONTAINER_STATES = {"IN_PROGRESS", "FINISHED", "PUBLISHED", "ERROR", "EXPIRED"}


class PublishError(Exception):
    """Fatal, operator-facing failure. Partial state is preserved by callers."""


# --------------------------------------------------------------------------
# Small utilities
# --------------------------------------------------------------------------

def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def ffprobe(path: Path) -> dict[str, Any]:
    """Return duration/codecs/resolution. Raises PublishError if ffprobe fails."""
    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error", "-print_format", "json",
                "-show_format", "-show_streams", str(path),
            ],
            capture_output=True, text=True, timeout=60, check=True,
        ).stdout
    except FileNotFoundError:
        raise PublishError("ffprobe not found. Install ffmpeg to validate renders.")
    except subprocess.CalledProcessError as exc:
        raise PublishError(f"ffprobe failed for {path}: {exc.stderr.strip()}")
    data = json.loads(out)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), {})
    duration = float(data.get("format", {}).get("duration") or video.get("duration") or 0.0)
    return {
        "duration_sec": duration,
        "width": video.get("width"),
        "height": video.get("height"),
        "video_codec": (video.get("codec_name") or "").lower(),
        "audio_codec": (audio.get("codec_name") or "").lower(),
        "size_bytes": int(data.get("format", {}).get("size") or path.stat().st_size),
    }


# --------------------------------------------------------------------------
# Sheet + episode state
# --------------------------------------------------------------------------

def sheet_rows() -> list[dict[str, Any]]:
    if not TOPICS_XLSX.exists():
        return []
    import openpyxl  # local import: only needed for sheet updates
    ws = openpyxl.load_workbook(TOPICS_XLSX, read_only=True, data_only=True)["topics"]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
    header = [str(h) if h is not None else "" for h in rows[0]]
    return [dict(zip(header, r)) for r in rows[1:] if any(c is not None for c in r)]


def sheet_row(episode_id: str) -> dict[str, Any] | None:
    for row in sheet_rows():
        if str(row.get("episode_id") or "").strip() == episode_id:
            return row
    return None


def set_sheet_status(episode_id: str, status: str, note: str | None = None) -> bool:
    try:
        import openpyxl
    except ImportError:
        return False
    if not TOPICS_XLSX.exists():
        return False
    wb = openpyxl.load_workbook(TOPICS_XLSX)
    ws = wb["topics"]
    header = [str(c.value) if c.value is not None else "" for c in ws[1]]
    try:
        id_col = header.index("episode_id") + 1
        status_col = header.index("status") + 1
    except ValueError:
        return False
    notes_col = header.index("notes") + 1 if "notes" in header else None
    for r in range(2, ws.max_row + 1):
        if str(ws.cell(r, id_col).value or "").strip() == episode_id:
            ws.cell(r, status_col).value = status
            if note and notes_col:
                existing = ws.cell(r, notes_col).value
                ws.cell(r, notes_col).value = (
                    f"{existing} | " if existing else ""
                ) + f"{now_iso()} {note}"
            wb.save(TOPICS_XLSX)
            return True
    return False


def load_state(episode_id: str) -> dict[str, Any]:
    path = EPISODES_DIR / episode_id / "state.json"
    if path.exists():
        return load_json(path)
    return {"episode_id": episode_id, "status": "pending", "errors": []}


def save_state(state: dict[str, Any]) -> None:
    state["updated_at"] = now_iso()
    save_json(EPISODES_DIR / state["episode_id"] / "state.json", state)


def episode_sidecar(episode_id: str) -> Path:
    return RENDERS_DIR / f"{episode_id}.publish.json"


# --------------------------------------------------------------------------
# Published log (audit trail)
# --------------------------------------------------------------------------

def load_published_log() -> list[dict[str, Any]]:
    if not PUBLISHED_LOG.exists():
        return []
    data = load_json(PUBLISHED_LOG)
    return data if isinstance(data, list) else []


def append_published_log(record: dict[str, Any]) -> None:
    log = load_published_log()
    log.append(record)
    save_json(PUBLISHED_LOG, log)


def published_record(episode_id: str) -> dict[str, Any] | None:
    for rec in reversed(load_published_log()):
        if rec.get("episode_id") == episode_id:
            return rec
    return None


def destination_published(episode_id: str, destination: str) -> bool:
    """True if this destination already has a completed publish for the episode."""
    for rec in load_published_log():
        if rec.get("episode_id") != episode_id:
            continue
        if destination == "youtube" and rec.get("youtube", {}).get("video_id"):
            return True
        if destination == "instagram" and rec.get("instagram", {}).get("media_id"):
            return True
    return False


# --------------------------------------------------------------------------
# Validation (no network)
# --------------------------------------------------------------------------

def validate(episode_id: str) -> dict[str, Any]:
    """Run every local check. Returns a report dict; report['ok'] gates publish."""
    errors: list[str] = []
    warnings: list[str] = []
    info: dict[str, Any] = {"episode_id": episode_id}

    video = RENDERS_DIR / f"{episode_id}.mp4"
    cover = RENDERS_DIR / f"{episode_id}_cover.jpg"
    sidecar_path = episode_sidecar(episode_id)

    # --- file presence -----------------------------------------------------
    for label, p in (("video", video), ("cover", cover), ("sidecar", sidecar_path)):
        if not p.exists():
            errors.append(f"missing {label} file: {p}")
        elif p.stat().st_size == 0:
            errors.append(f"empty {label} file: {p}")
    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings, "info": info}

    info["paths"] = {"video": str(video), "cover": str(cover), "sidecar": str(sidecar_path)}

    # --- sidecar schema ----------------------------------------------------
    try:
        sidecar = load_json(sidecar_path)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        errors.append(f"sidecar is not valid JSON: {exc}")
        sidecar = {}

    if sidecar:
        if str(sidecar.get("episode_id") or "") != episode_id:
            errors.append(
                f"sidecar episode_id {sidecar.get('episode_id')!r} != expected {episode_id!r}"
            )
        for key in ("sidecar_version", "video_file", "cover_file", "thumbOffsetMs",
                    "youtube", "instagram", "sources", "content_hash"):
            if key not in sidecar:
                errors.append(f"sidecar missing required field: {key}")

    yt = sidecar.get("youtube") or {}
    ig = sidecar.get("instagram") or {}

    # --- video properties --------------------------------------------------
    probe = ffprobe(video)
    info.update(probe)
    if (probe["width"], probe["height"]) != (EXPECTED_WIDTH, EXPECTED_HEIGHT):
        errors.append(
            f"resolution {probe['width']}x{probe['height']} != {EXPECTED_WIDTH}x{EXPECTED_HEIGHT}"
        )
    if probe["video_codec"] != EXPECTED_VIDEO_CODEC:
        errors.append(f"video codec {probe['video_codec']!r} != {EXPECTED_VIDEO_CODEC!r}")
    if probe["audio_codec"] != EXPECTED_AUDIO_CODEC:
        errors.append(f"audio codec {probe['audio_codec']!r} != {EXPECTED_AUDIO_CODEC!r}")
    if not MIN_DURATION_SEC <= probe["duration_sec"] <= MAX_DURATION_SEC:
        errors.append(
            f"duration {probe['duration_sec']:.1f}s outside editorial window "
            f"{MIN_DURATION_SEC:g}–{MAX_DURATION_SEC:g}s"
        )

    # --- thumb offset ------------------------------------------------------
    thumb_ms = sidecar.get("thumbOffsetMs")
    if not isinstance(thumb_ms, (int, float)) or thumb_ms < 0:
        errors.append(f"thumbOffsetMs must be a non-negative number, got {thumb_ms!r}")
    elif thumb_ms > probe["duration_sec"] * 1000:
        errors.append(
            f"thumbOffsetMs {thumb_ms} exceeds video duration "
            f"{probe['duration_sec'] * 1000:.0f}ms"
        )
    else:
        info["cover_frame_sec"] = round(thumb_ms / 1000, 2)

    # --- metadata ----------------------------------------------------------
    title = str(yt.get("title") or "")
    description = str(yt.get("description") or "")
    tags = yt.get("tags") or []
    caption = str(ig.get("caption") or "")
    hashtags = ig.get("hashtags") or []
    sources = sidecar.get("sources") or []

    if not title.strip():
        errors.append("youtube.title is empty")
    elif len(title) > YOUTUBE_TITLE_MAX:
        errors.append(f"youtube.title {len(title)} chars > {YOUTUBE_TITLE_MAX}")
    elif len(title) > CURIO_TITLE_MAX:
        warnings.append(f"youtube.title {len(title)} chars > CurioPuff limit {CURIO_TITLE_MAX}")
    if not description.strip():
        errors.append("youtube.description is empty")
    if not isinstance(tags, list) or not tags:
        errors.append("youtube.tags must be a non-empty list")
    if not caption.strip():
        errors.append("instagram.caption is empty")
    elif len(caption) > IG_CAPTION_MAX:
        errors.append(f"instagram.caption {len(caption)} chars > {IG_CAPTION_MAX}")
    if not isinstance(hashtags, list) or not hashtags:
        errors.append("instagram.hashtags must be a non-empty list")
    elif len(hashtags) > IG_HASHTAG_MAX:
        errors.append(f"instagram.hashtags {len(hashtags)} > {IG_HASHTAG_MAX}")
    elif any(not re.fullmatch(r"#?\w+", str(h)) for h in hashtags):
        errors.append("instagram.hashtags entries must be word characters, optionally # prefixed")
    if not isinstance(sources, list) or not sources:
        errors.append("sources must be a non-empty list")
    else:
        info["sources"] = sources

    # Instagram cover rule: exactly one of thumb_offset / cover_url at send time.
    if ig.get("coverUrl") and not isinstance(ig.get("coverUrl"), str):
        errors.append("instagram.coverUrl must be a string URL or null")

    # --- source integrity vs topic sheet -----------------------------------
    row = sheet_row(episode_id)
    if row is None:
        warnings.append(f"episode {episode_id} not found in topics.xlsx; skipping source check")
    else:
        sheet_sources = str(row.get("sources") or "")
        sheet_urls = set(re.findall(r"https?://\S+", sheet_sources))
        if not sheet_urls:
            errors.append("topic sheet row has no sources (sources column empty)")
        elif isinstance(sources, list):
            sidecar_urls = {str(s) for s in sources}
            unsupported = {
                u for u in sidecar_urls
                if u.startswith("http") and not any(u.rstrip(").,") in s for s in sheet_urls)
            }
            if unsupported:
                errors.append(
                    "sidecar cites sources not present in the topic sheet: "
                    + ", ".join(sorted(unsupported))
                )
        for field in ("topic", "key_points"):
            if not str(row.get(field) or "").strip():
                errors.append(f"topic sheet column {field!r} is empty")

    # --- duplicate publication --------------------------------------------
    dupes = [d for d in ("youtube", "instagram") if destination_published(episode_id, d)]
    if dupes:
        warnings.append(
            "already published to: " + ", ".join(dupes)
            + " (a real publish needs --force with --force-reason)"
        )

    # --- hashes ------------------------------------------------------------
    info["sha256"] = {
        "video": sha256_file(video),
        "cover": sha256_file(cover),
        "sidecar": sha256_file(sidecar_path),
    }
    info["file_size_bytes"] = probe["size_bytes"]
    info["sidecar_version"] = sidecar.get("sidecar_version")
    info["content_hash"] = sidecar.get("content_hash")
    info["privacy_status"] = yt.get("privacyStatus", "private")

    return {"ok": not errors, "errors": errors, "warnings": warnings, "info": info,
            "sidecar": sidecar}


# --------------------------------------------------------------------------
# Review summary
# --------------------------------------------------------------------------

def print_review(report: dict[str, Any]) -> None:
    info = report.get("info", {})
    sidecar = report.get("sidecar") or {}
    yt = sidecar.get("youtube") or {}
    ig = sidecar.get("instagram") or {}
    print("=" * 64)
    print(f"REVIEW PACKAGE — {info.get('episode_id')}")
    print("=" * 64)
    print(f"  video          {info.get('paths', {}).get('video', '?')}")
    print(f"  cover          {info.get('paths', {}).get('cover', '?')}")
    print(f"  duration       {info.get('duration_sec', 0):.1f}s")
    print(f"  resolution     {info.get('width', '?')}x{info.get('height', '?')} "
          f"({info.get('video_codec', '?')}/{info.get('audio_codec', '?')})")
    print(f"  cover frame    {info.get('cover_frame_sec', '?')}s")
    print(f"  yt title       {yt.get('title', '')}")
    print(f"  yt description {str(yt.get('description', ''))[:200]}"
          f"{'…' if len(str(yt.get('description', ''))) > 200 else ''}")
    print(f"  yt tags        {', '.join(map(str, yt.get('tags', [])))}")
    print(f"  ig caption     {str(ig.get('caption', ''))[:200]}"
          f"{'…' if len(str(ig.get('caption', ''))) > 200 else ''}")
    print(f"  ig hashtags    {' '.join(map(str, ig.get('hashtags', [])))}")
    print(f"  citations      {len(info.get('sources', []))} source(s)")
    for s in info.get("sources", []):
        print(f"                 - {s}")
    print("  sha256")
    for k, v in (info.get("sha256") or {}).items():
        print(f"                 {k:8} {v}")
    print("-" * 64)
    for w in report.get("warnings", []):
        print(f"  WARNING: {w}")
    for e in report.get("errors", []):
        print(f"  ERROR:   {e}")
    print("-" * 64)
    print(f"  RESULT: {'PASSED — ready for review' if report['ok'] else 'FAILED — do not publish'}")


# --------------------------------------------------------------------------
# Credentials (never logged)
# --------------------------------------------------------------------------

def _restrict(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def require_creds(destination: str) -> None:
    if destination in ("youtube", "both") and not YOUTUBE_TOKEN.exists():
        if not YOUTUBE_CLIENT_SECRET.exists():
            raise PublishError(
                f"YouTube OAuth client missing. Put it at {YOUTUBE_CLIENT_SECRET} (0600)."
            )
        raise PublishError(
            f"YouTube token not initialized. Run: python3 uploader/publish.py "
            f"<episode_id> --destination youtube --approval \"APPROVE YOUTUBE PRIVATE\" "
            f"once interactively to complete the OAuth consent flow ({YOUTUBE_TOKEN})."
        )
    if destination in ("instagram", "both") and not META_ENV.exists():
        raise PublishError(f"Meta credentials missing. Put them at {META_ENV} (0600).")


def youtube_client():
    """Build an authorized YouTube API client. Lazy import; never logs secrets."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = None
    if YOUTUBE_TOKEN.exists():
        creds = Credentials.from_authorized_user_file(str(YOUTUBE_TOKEN), [YOUTUBE_UPLOAD_SCOPE])
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        YOUTUBE_TOKEN.write_text(creds.to_json(), encoding="utf-8")
        _restrict(YOUTUBE_TOKEN)
    if not creds or not creds.valid:
        raise PublishError(f"YouTube credentials invalid or missing: {YOUTUBE_TOKEN}")
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def youtube_token_init() -> None:
    """Interactive first-run OAuth consent flow (runs only on a real publish)."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not YOUTUBE_CLIENT_SECRET.exists():
        raise PublishError(
            f"YouTube OAuth client secret not found at {YOUTUBE_CLIENT_SECRET}. "
            "Create an OAuth client (Desktop app) in Google Cloud Console with the "
            f"{YOUTUBE_UPLOAD_SCOPE} scope and save it there with 0600 permissions."
        )
    flow = InstalledAppFlow.from_client_secrets_file(
        str(YOUTUBE_CLIENT_SECRET), [YOUTUBE_UPLOAD_SCOPE]
    )
    creds = flow.run_local_server(port=0, prompt="consent")
    CRED_DIR.mkdir(parents=True, exist_ok=True)
    YOUTUBE_TOKEN.write_text(creds.to_json(), encoding="utf-8")
    _restrict(YOUTUBE_TOKEN)
    print(f"  wrote {YOUTUBE_TOKEN} (0600)")


def meta_env() -> dict[str, str]:
    """Parse ~/.config/curiopuff/meta.env. Values never printed."""
    env: dict[str, str] = {}
    for line in META_ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        env[k.strip()] = v.strip().strip('"').strip("'")
    missing = [k for k in ("IG_USER_ID", "META_ACCESS_TOKEN") if not env.get(k)]
    if missing:
        raise PublishError(f"{META_ENV} missing keys: {', '.join(missing)}")
    return env


# --------------------------------------------------------------------------
# YouTube publish
# --------------------------------------------------------------------------

def publish_youtube(episode_id: str, sidecar: dict[str, Any], report: dict[str, Any],
                    approval: str, approved_at: str) -> dict[str, Any]:
    from googleapiclient.http import MediaFileUpload

    yt = sidecar.get("youtube") or {}
    video_path = RENDERS_DIR / f"{episode_id}.mp4"

    if not YOUTUBE_TOKEN.exists():
        print("  YouTube token not initialized — starting OAuth consent flow…")
        youtube_token_init()

    body = {
        "snippet": {
            "title": str(yt.get("title")),
            "description": str(yt.get("description")),
            "tags": [str(t) for t in (yt.get("tags") or [])],
            "categoryId": "27",  # Education
        },
        "status": {
            "privacyStatus": "private",   # never public on first upload
            "selfDeclaredMadeForKids": False,
        },
    }
    print(f"  uploading {video_path.name} to YouTube (privacyStatus=private)…")
    media = MediaFileUpload(str(video_path), mimetype="video/mp4",
                            chunksize=8 * 1024 * 1024, resumable=True)
    request = youtube_client().videos().insert(
        part="snippet,status", body=body, media_body=media
    )
    response = None
    while response is None:
        progress, response = request.next_chunk()
        if progress:
            print(f"    {int(progress.progress() * 100)}%")
    video_id = response["id"]
    studio_url = f"https://studio.youtube.com/video/{video_id}/edit"
    print(f"  YouTube video ID: {video_id}")
    print(f"  Studio:           {studio_url}")
    print("  Privacy:          private (making it public needs separate approval)")

    return {
        "privacy_status": "private",
        "video_id": video_id,
        "studio_url": studio_url,
        "state": "uploaded",
        "at": now_iso(),
        "approved_by": "operator",
        "approved_at": approved_at,
        "approval_phrase": approval,
    }


# --------------------------------------------------------------------------
# Instagram publish (container lifecycle + resume)
# --------------------------------------------------------------------------

def _ig_request(method: str, url: str, *, params: dict | None = None,
                data: dict | None = None, timeout: int = 120):
    import requests
    resp = requests.request(method, url, params=params, data=data, timeout=timeout)
    try:
        payload = resp.json()
    except ValueError:
        payload = {"raw": resp.text[:500]}
    if resp.status_code >= 400 or payload.get("error"):
        err = payload.get("error", {})
        raise PublishError(
            f"Meta API {method} {url.split('?')[0]} -> HTTP {resp.status_code}: "
            f"{err.get('message', payload)}"
        )
    return payload


def ig_publish(episode_id: str, sidecar: dict[str, Any], report: dict[str, Any],
               approval: str, approved_at: str, fresh_container: bool) -> dict[str, Any]:
    env = meta_env()
    user_id = env["IG_USER_ID"]
    token = env["META_ACCESS_TOKEN"]
    base = "https://graph.facebook.com/v21.0"
    video_path = RENDERS_DIR / f"{episode_id}.mp4"
    cover_path = RENDERS_DIR / f"{episode_id}_cover.jpg"
    ig = sidecar.get("instagram") or {}

    prior = published_record(episode_id) or {}
    prior_ig = prior.get("instagram") or {}
    state = load_state(episode_id)
    saved = (state.get("publish") or {}).get("instagram") or {}
    container_id = saved.get("container_id") or prior_ig.get("container_id")
    sha = report["info"]["sha256"]["video"]

    # Recovery: never re-upload while a valid container for this hash exists.
    if container_id and not fresh_container:
        if saved.get("file_sha256") not in (None, sha) and prior_ig.get("file_sha256") not in (None, sha):
            print("  existing container belongs to a different file; creating a new one")
            container_id = None
        else:
            status = _ig_request("GET", f"{base}/{container_id}",
                                 params={"fields": "status", "access_token": token})
            st = status.get("status", "ERROR")
            print(f"  reusing container {container_id} (status={st})")
            if st == "PUBLISHED":
                print("  container already published — nothing to do")
                return {**prior_ig, "state": "PUBLISHED", "at": now_iso()}
            if st == "EXPIRED" or st == "ERROR":
                print(f"  container {st} — creating a fresh one")
                container_id = None
    elif container_id and fresh_container:
        print("  --fresh-ig-container: ignoring existing container "
              f"{container_id}")
        container_id = None

    if not container_id:
        # Cover rule: exactly one of thumb_offset / cover_url.
        thumb_ms = sidecar.get("thumbOffsetMs")
        cover_url = ig.get("coverUrl")
        if cover_url and thumb_ms is not None:
            raise PublishError(
                "Instagram cover rule violated: sidecar provides both coverUrl and "
                "thumbOffsetMs. The uploader sends exactly one."
            )
        params: dict[str, Any] = {
            "media_type": "REELS",
            "video_url": str(video_path),   # Meta fetches the file
            "caption": str(ig.get("caption") or ""),
            "access_token": token,
        }
        if cover_url:
            params["cover_url"] = str(cover_url)
        elif thumb_ms is not None:
            params["thumb_offset"] = str(int(thumb_ms))
        print("  creating Reels container…")
        created = _ig_request("POST", f"{base}/{user_id}/media", params=params)
        container_id = created["id"]
        print(f"  container_id: {container_id}")
        state.setdefault("publish", {}).setdefault("instagram", {}).update(
            {"container_id": container_id, "file_sha256": sha, "state": "IN_PROGRESS"}
        )
        save_state(state)

    # Poll until FINISHED (FINISHED = ready to publish, not yet published).
    deadline = time.time() + 600
    while True:
        status = _ig_request("GET", f"{base}/{container_id}",
                             params={"fields": "status", "access_token": token})
        st = status.get("status", "ERROR")
        print(f"  container status: {st}")
        if st == "FINISHED":
            break
        if st in ("ERROR", "EXPIRED"):
            state["publish"]["instagram"].update({"state": st})
            save_state(state)
            raise PublishError(
                f"Instagram container {container_id} is {st}. State preserved; "
                f"retry with --fresh-ig-container after fixing the asset."
            )
        if time.time() > deadline:
            state["publish"]["instagram"].update({"state": "IN_PROGRESS"})
            save_state(state)
            raise PublishError(
                f"Timed out polling container {container_id}. State preserved; "
                f"run /curiopuff/retry-instagram {episode_id} to resume."
            )
        time.sleep(5)

    print("  publishing container…")
    published = _ig_request("POST", f"{base}/{container_id}/media_publish",
                            params={"access_token": token})
    creation_id = published.get("id")
    media = _ig_request("GET", f"{base}/{creation_id}",
                        params={"fields": "id,permalink", "access_token": token})
    permalink = media.get("permalink", "")
    print(f"  media_id:  {creation_id}")
    print(f"  permalink: {permalink}")

    return {
        "container_id": container_id,
        "creation_id": creation_id,
        "media_id": creation_id,
        "permalink": permalink,
        "state": "PUBLISHED",
        "at": now_iso(),
        "file_sha256": sha,
        "approved_by": "operator",
        "approved_at": approved_at,
        "approval_phrase": approval,
    }


# --------------------------------------------------------------------------
# Publish orchestration
# --------------------------------------------------------------------------

def build_record(episode_id: str, report: dict[str, Any], destination: str,
                 approval: str, approved_at: str) -> dict[str, Any]:
    info = report["info"]
    prior = published_record(episode_id) or {}
    return {
        "episode_id": episode_id,
        "sidecar_version": info.get("sidecar_version"),
        "file_sha256": info.get("sha256", {}).get("video"),
        "file_size_bytes": info.get("file_size_bytes"),
        "duration_sec": info.get("duration_sec"),
        "resolution": f"{info.get('width')}x{info.get('height')}",
        "approved_by": "operator",
        "approved_at": approved_at,
        "approval_phrase": approval,
        "selected_destination": destination,
        "youtube": prior.get("youtube", {
            "privacy_status": None, "video_id": None, "studio_url": None, "state": "pending"}),
        "instagram": prior.get("instagram", {
            "container_id": None, "creation_id": None, "media_id": None,
            "permalink": None, "state": "pending"}),
        "previous_releases": prior.get("previous_releases", []),
        "overrides": [],
        "errors": [],
    }


def cmd_publish(args: argparse.Namespace) -> int:
    episode_id = args.episode_id
    approval = (args.approval or "").strip()
    destinations = set()

    # --- approval gate (skipped for --dry-run, which never publishes) ------
    if args.dry_run:
        report = validate(episode_id)
        print_review(report)
        print("\nDry-run complete. No network calls were made.")
        print("Reply with an exact approval phrase to publish.")
        return 0 if report["ok"] else 1

    if approval in REJECTIONS:
        print(f"Operator replied {approval}. Nothing will be published.")
        return 0
    if approval not in APPROVALS:
        print("REFUSED: an exact approval phrase is required.")
        print('  Valid: "APPROVE YOUTUBE PRIVATE" | "APPROVE INSTAGRAM" | '
              '"APPROVE BOTH" | "REJECT" | "REVISE"')
        print('  (a plain "yes" or "ok" is not an approval)')
        return 2
    destinations = APPROVALS[approval]

    if args.destination:
        requested = set()
        for d in args.destination:
            requested |= {"youtube", "instagram"} if d == "both" else {d}
        if not requested <= destinations:
            print(f"REFUSED: {approval} does not authorize {sorted(requested - destinations)}.")
            return 2
        destinations = requested

    # --- validate ----------------------------------------------------------
    report = validate(episode_id)
    print_review(report)
    if not report["ok"]:
        print("\nDry-run failed. Nothing published. Fix the errors above and re-run.")
        return 1

    # --- duplicate protection ---------------------------------------------
    for d in sorted(destinations):
        if destination_published(episode_id, d):
            if not (args.force and args.force_reason):
                print(f"\nREFUSED: {episode_id} is already published to {d}.")
                print("  Re-publishing requires both --force and --force-reason.")
                return 3
            print(f"\nFORCED re-publish to {d}: {args.force_reason}")

    # --- credentials only now ---------------------------------------------
    require_creds("both" if destinations == {"youtube", "instagram"}
                  else next(iter(destinations)))

    # --- final interactive confirmation ------------------------------------
    print("\nFINAL PAYLOAD")
    print(f"  episode     {episode_id}")
    print(f"  destination {', '.join(sorted(destinations))}")
    print(f"  video_id/…  sha256 {report['info']['sha256']['video'][:16]}…")
    if "youtube" in destinations:
        print(f"  youtube     privacyStatus=private | "
              f"title={(report['sidecar'].get('youtube') or {}).get('title')!r}")
    if "instagram" in destinations:
        print(f"  instagram   caption={((report['sidecar'].get('instagram') or {}).get('caption') or '')[:80]!r}")
    if not args.confirm:
        if not sys.stdin.isatty():
            print("\nREFUSED: non-interactive session requires --confirm PUBLISH.")
            return 4
        typed = input('\nType "PUBLISH" to continue: ').strip()
        if typed != "PUBLISH":
            print("Cancelled. Nothing published.")
            return 0
    elif args.confirm != "PUBLISH":
        print('REFUSED: --confirm must be exactly "PUBLISH".')
        return 4

    approved_at = now_iso()
    record = build_record(episode_id, report, ",".join(sorted(destinations)),
                          approval, approved_at)
    record["overrides"] = [o for o in (
        "--force" if args.force else None,
        f"--force-reason: {args.force_reason}" if args.force_reason else None,
        "--fresh-ig-container" if args.fresh_ig_container else None,
    ) if o]

    failures: list[str] = []
    if "youtube" in destinations:
        try:
            record["youtube"] = publish_youtube(
                episode_id, report["sidecar"], report, approval, approved_at)
        except PublishError as exc:
            record["errors"].append(f"youtube: {exc}")
            failures.append(f"youtube: {exc}")

    if "instagram" in destinations:
        try:
            record["instagram"] = ig_publish(
                episode_id, report["sidecar"], report, approval, approved_at,
                args.fresh_ig_container)
        except PublishError as exc:
            record["errors"].append(f"instagram: {exc}")
            failures.append(f"instagram: {exc}")
            print(f"  Instagram recovery state preserved. Resume with: "
                  f"python3 uploader/publish.py {episode_id} --destination instagram "
                  f"--approval \"APPROVE INSTAGRAM\"")

    # --- audit --------------------------------------------------------------
    append_published_log(record)

    state = load_state(episode_id)
    state.setdefault("publish", {})
    if record["youtube"].get("video_id"):
        state["publish"]["youtube"] = {
            k: record["youtube"].get(k)
            for k in ("video_id", "studio_url", "privacy_status", "at")}
    if record["instagram"].get("media_id") or record["instagram"].get("container_id"):
        state["publish"]["instagram"] = {
            k: record["instagram"].get(k)
            for k in ("container_id", "creation_id", "media_id", "permalink", "state", "at")}
        state["publish"]["instagram"]["file_sha256"] = report["info"]["sha256"]["video"]
    state["approval"] = {"phrase": approval, "at": approved_at,
                         "hashes_bound_to": report["info"]["sha256"]["video"]}
    state["status"] = "failed" if failures else "published"
    save_state(state)

    # --- topic sheet status -------------------------------------------------
    yt_ok = bool(record["youtube"].get("video_id"))
    ig_ok = bool(record["instagram"].get("media_id"))
    if yt_ok and ig_ok:
        new_status = "published_both"
    elif yt_ok:
        new_status = "published_youtube_private"
    elif ig_ok:
        new_status = "published_instagram"
    else:
        new_status = "failed"
    if not set_sheet_status(episode_id, new_status,
                            note="; ".join(failures) if failures else "published"):
        print(f"  note: could not update topics.xlsx status to {new_status}")

    print("-" * 64)
    if failures:
        print("PARTIAL/FAILED PUBLISH:")
        for f in failures:
            print(f"  - {f}")
        print(f"  Audit record appended to {PUBLISHED_LOG}")
        return 1
    print(f"PUBLISHED ({new_status}). Audit record appended to {PUBLISHED_LOG}")
    if yt_ok:
        print(f"  Verify in YouTube Studio: {record['youtube']['studio_url']}")
        print("  Post-upload checks: playback, mobile framing, captions, thumbnail,")
        print("  title/description, tags, privacy status. Making it public requires")
        print("  a separate, later approval.")
    if ig_ok:
        print(f"  Instagram permalink: {record['instagram']['permalink']}")
    return 0


def cmd_retry_instagram(args: argparse.Namespace) -> int:
    """Resume an Instagram publish without re-uploading when a container exists."""
    args.destination = ["instagram"]
    args.force = False
    args.force_reason = None
    args.fresh_ig_container = getattr(args, "fresh_ig_container", False)
    args.dry_run = False
    return cmd_publish(args)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="publish.py",
                                description="CurioPuff local uploader / validator")
    p.add_argument("episode_id", help="episode ID, e.g. ep03_sleep_debt")
    p.add_argument("--dry-run", action="store_true",
                   help="validate only; zero network calls")
    p.add_argument("--destination", action="append",
                   choices=["youtube", "instagram", "both"],
                   help="restrict the approval to a destination (repeatable)")
    p.add_argument("--approval", help="exact approval phrase from the operator")
    p.add_argument("--confirm", help='must be exactly "PUBLISH" for non-interactive runs')
    p.add_argument("--force", action="store_true",
                   help="allow re-publishing an already-published destination")
    p.add_argument("--force-reason", help="required with --force; recorded in the audit log")
    p.add_argument("--fresh-ig-container", action="store_true",
                   help="abandon an existing Instagram container (otherwise it is reused)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.force and not args.force_reason:
        print("REFUSED: --force requires --force-reason.")
        return 3
    try:
        if getattr(args, "_retry_instagram", False):
            return cmd_retry_instagram(args)
        return cmd_publish(args)
    except PublishError as exc:
        print(f"\nSTOPPED: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
