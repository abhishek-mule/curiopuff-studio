"""YouTube adapter.

Privacy is always ``private``. Making a video public is a separate, later,
explicitly approved act — this module has no code path that sets ``public``.

Credentials come from ``~/.config/curiopuff/`` only, are never printed, never
logged, and never enter the repository. The token file is chmod-0600 on write.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core import (
    YOUTUBE_CLIENT_SECRET,
    YOUTUBE_TOKEN,
    YOUTUBE_UPLOAD_SCOPE,
    PipelineError,
    load_json,
    now_iso,
    restrict,
)
from ..manifest import artifact_path

PRIVACY = "private"
CATEGORY_EDUCATION = "27"   # YouTube Data API category id


# --------------------------------------------------------------------------
# Credentials (never logged)
# --------------------------------------------------------------------------

def _require_sdk() -> None:
    try:
        import googleapiclient  # noqa: F401
        from google.oauth2 import credentials  # noqa: F401
    except ImportError as exc:
        raise PipelineError(
            "YouTube client libraries are not installed.",
            hint="pip install google-api-python-client google-auth google-auth-oauthlib",
        ) from exc


def client():
    """Authorised YouTube client. Refreshes the token in place when needed."""
    _require_sdk()
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    if not YOUTUBE_TOKEN.exists():
        raise PipelineError(
            f"YouTube token missing at {YOUTUBE_TOKEN}.",
            hint="Run `python -m pipeline auth youtube` once to complete the "
                 "OAuth consent flow.",
        )
    creds = Credentials.from_authorized_user_file(str(YOUTUBE_TOKEN), [YOUTUBE_UPLOAD_SCOPE])
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        YOUTUBE_TOKEN.write_text(creds.to_json(), encoding="utf-8")
        restrict(YOUTUBE_TOKEN)
    if not creds.valid:
        raise PipelineError(f"YouTube credentials are invalid: {YOUTUBE_TOKEN}")
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def auth() -> Path:
    """One-time interactive OAuth consent. Writes a 0600 token file."""
    _require_sdk()
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise PipelineError(
            "google-auth-oauthlib is required for the first-run consent flow.",
            hint="pip install google-auth-oauthlib",
        ) from exc

    if not YOUTUBE_CLIENT_SECRET.exists():
        raise PipelineError(
            f"YouTube OAuth client secret not found at {YOUTUBE_CLIENT_SECRET}.",
            hint="Create a Desktop-app OAuth client in Google Cloud Console with "
                 f"scope {YOUTUBE_UPLOAD_SCOPE}, save it there, chmod 600.",
        )
    flow = InstalledAppFlow.from_client_secrets_file(
        str(YOUTUBE_CLIENT_SECRET), [YOUTUBE_UPLOAD_SCOPE]
    )
    creds = flow.run_local_server(port=0, prompt="consent")
    YOUTUBE_TOKEN.parent.mkdir(parents=True, exist_ok=True)
    YOUTUBE_TOKEN.write_text(creds.to_json(), encoding="utf-8")
    restrict(YOUTUBE_TOKEN)
    return YOUTUBE_TOKEN


def credentials_present() -> bool:
    return YOUTUBE_TOKEN.exists() or YOUTUBE_CLIENT_SECRET.exists()


# --------------------------------------------------------------------------
# Payload
# --------------------------------------------------------------------------

def metadata(manifest: dict[str, Any]) -> dict[str, Any]:
    path = artifact_path(manifest, "metadata")
    if path is None or not path.exists():
        raise PipelineError("No metadata artifact stamped on the manifest.")
    data = load_json(path, {}) or {}
    return data.get("youtube") or data


def build_payload(manifest: dict[str, Any]) -> dict[str, Any]:
    """The exact request body. Pure — no network, no mutation."""
    meta = metadata(manifest)
    title = str(meta.get("title") or "").strip()
    description = str(meta.get("description") or "").strip()
    tags = [str(t).strip() for t in (meta.get("tags") or []) if str(t).strip()]
    if not title:
        raise PipelineError("Refusing to build a YouTube payload with an empty title.")
    return {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": CATEGORY_EDUCATION,
        },
        "status": {
            "privacyStatus": PRIVACY,
            "selfDeclaredMadeForKids": bool(meta.get("made_for_kids", False)),
        },
    }


def dry_run(manifest: dict[str, Any]) -> dict[str, Any]:
    video = artifact_path(manifest, "video")
    if video is None:
        raise PipelineError("No video artifact stamped on the manifest.")
    payload = build_payload(manifest)
    approval = (manifest.get("approvals") or {}).get("youtube") or {}
    return {
        "destination": "youtube",
        "network_calls": 0,
        "file": str(video),
        "bytes": video.stat().st_size,
        "payload": payload,
        "privacy": PRIVACY,
        "approval_phrase": approval.get("phrase"),
        "approved_at": approval.get("at"),
        "content_sha256": (manifest.get("artifacts") or {}).get("video", {}).get("sha256"),
    }


# --------------------------------------------------------------------------
# Publish
# --------------------------------------------------------------------------

def publish(manifest: dict[str, Any], *, dry_run_only: bool = False) -> dict[str, Any]:
    """Upload once. The caller must have verified approval and the ledger."""
    existing = (manifest.get("publishes") or {}).get("youtube")
    if existing and existing.get("video_id"):
        return {**existing, "state": "already_uploaded", "at": existing.get("at")}

    payload = build_payload(manifest)
    if dry_run_only:
        return {"dry_run": True, "payload": payload}

    _require_sdk()
    from googleapiclient.http import MediaFileUpload

    video = artifact_path(manifest, "video")
    if video is None or not video.exists():
        raise PipelineError("Video artifact is missing; cannot upload.")

    media_body = MediaFileUpload(str(video), mimetype="video/mp4",
                                 chunksize=8 * 1024 * 1024, resumable=True)
    request = client().videos().insert(
        part="snippet,status", body=payload, media_body=media_body
    )

    response = None
    progress_log: list[int] = []
    while response is None:
        status, response = request.next_chunk()
        if status:
            pct = int(status.progress() * 100)
            if pct >= (progress_log[-1] if progress_log else 0) + 25:
                progress_log.append(pct)
                print(f"    upload {pct}%")

    video_id = response["id"]
    return {
        "platform": "youtube",
        "video_id": video_id,
        "studio_url": f"https://studio.youtube.com/video/{video_id}/edit",
        "watch_url": f"https://youtube.com/shorts/{video_id}",
        "privacy": PRIVACY,
        "state": "private",
        "at": now_iso(),
        "content_sha256": (manifest.get("artifacts") or {}).get("video", {}).get("sha256"),
        "snippet_sha256": payload["snippet"].get("title"),
    }


def receipt_from(manifest: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    approval = (manifest.get("approvals") or {}).get("youtube") or {}
    return {
        **result,
        "approval_phrase": approval.get("phrase"),
        "approved_at": approval.get("at"),
        "approved_by": approval.get("reviewer"),
    }
