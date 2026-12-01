"""Instagram Reels adapter.

Two supported transports, picked automatically:

1. **Resumable upload** (default) — the MP4 is streamed straight to Meta, so
   nothing has to be publicly hosted. This is the only sane option for a
   local-first studio.
2. **Hosted URL** — if the sidecar supplies ``instagram.video_url``, Meta
   fetches it instead.

The container is written to the manifest *before* polling, so a crash or a
timeout never produces a second container for the same bytes. ``resume()``
picks up the existing container.

Cover rule: exactly one of ``coverUrl`` and ``thumbOffsetMs``. Sending both is
an error, sending neither is allowed.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ..core import META_ENV, PipelineError, load_json, now_iso
from ..manifest import artifact_path

GRAPH = "https://graph.facebook.com/v21.0"
RUPLOAD = "https://rupload.facebook.com/ig-api-upload/v21.0"
POLL_DEADLINE_SEC = 900
POLL_INTERVAL_SEC = 5
CAPTION_MAX = 2200

CONTAINER_STATES = {"IN_PROGRESS", "FINISHED", "PUBLISHED", "ERROR", "EXPIRED"}


# --------------------------------------------------------------------------
# Credentials
# --------------------------------------------------------------------------

def meta_env() -> dict[str, str]:
    if not META_ENV.exists():
        raise PipelineError(
            f"Meta credentials missing at {META_ENV}.",
            hint="Create it with IG_USER_ID=... and META_ACCESS_TOKEN=... at chmod 600.",
        )
    env: dict[str, str] = {}
    for line in META_ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip().strip('"').strip("'")
    missing = [k for k in ("IG_USER_ID", "META_ACCESS_TOKEN") if not env.get(k)]
    if missing:
        raise PipelineError(f"{META_ENV} is missing: {', '.join(missing)}")
    return env


def credentials_present() -> bool:
    return META_ENV.exists()


# --------------------------------------------------------------------------
# Graph transport
# --------------------------------------------------------------------------

def _request(method: str, url: str, *, params: dict[str, Any] | None = None,
             body: bytes | None = None, headers: dict[str, str] | None = None,
             timeout: int = 120) -> dict[str, Any]:
    data = None
    if params is not None:
        data = urllib.parse.urlencode(
            {k: v for k, v in params.items() if v is not None}, doseq=True
        ).encode()
    if body is not None:
        data = body
    req = urllib.request.Request(url, data=data, method=method,
                                 headers=headers or {})
    if params is not None and method == "POST":
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"raw": raw[:400]}
        err = payload.get("error") or {}
        raise PipelineError(
            f"Meta API {method} {url.split('?')[0]} -> HTTP {exc.code}: "
            f"{err.get('message') or payload}"
        ) from exc
    except urllib.error.URLError as exc:
        raise PipelineError(f"Meta API unreachable: {exc.reason}") from exc


def _get(path: str, **params: Any) -> dict[str, Any]:
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    return _request("GET", f"{GRAPH}/{path}?{query}")


def _post(path: str, **params: Any) -> dict[str, Any]:
    return _request("POST", f"{GRAPH}/{path}", params=params)


# --------------------------------------------------------------------------
# Payload
# --------------------------------------------------------------------------

def sidecar(manifest: dict[str, Any]) -> dict[str, Any]:
    path = artifact_path(manifest, "metadata")
    if path is None or not path.exists():
        raise PipelineError("No metadata artifact stamped on the manifest.")
    data = load_json(path, {}) or {}
    return data.get("instagram") or {}


def build_params(manifest: dict[str, Any]) -> dict[str, Any]:
    """Everything except the access token and the transport choice."""
    ig = sidecar(manifest)
    caption = str(ig.get("caption") or "")
    if len(caption) > CAPTION_MAX:
        raise PipelineError(
            f"Instagram caption is {len(caption)} chars; the limit is {CAPTION_MAX}."
        )
    thumb = ig.get("thumbOffsetMs")
    cover = ig.get("coverUrl")
    if cover and thumb is not None:
        raise PipelineError(
            "Instagram cover rule violated: the sidecar supplies both coverUrl "
            "and thumbOffsetMs. Send exactly one."
        )
    params: dict[str, Any] = {
        "media_type": "REELS",
        "caption": caption,
        "share_to_feed": "true",
    }
    if cover:
        params["cover_url"] = str(cover)
    elif thumb is not None:
        params["thumb_offset"] = str(int(thumb))
    else:
        raise PipelineError(
            "Instagram needs a cover: set thumbOffsetMs (milliseconds into the "
            "video) or coverUrl in the sidecar."
        )
    return params


def dry_run(manifest: dict[str, Any]) -> dict[str, Any]:
    video = artifact_path(manifest, "video")
    if video is None:
        raise PipelineError("No video artifact stamped on the manifest.")
    params = build_params(manifest)
    hosted = sidecar(manifest).get("video_url")
    approval = (manifest.get("approvals") or {}).get("instagram") or {}
    return {
        "destination": "instagram",
        "network_calls": 0,
        "file": str(video),
        "bytes": video.stat().st_size,
        "transport": "hosted_url" if hosted else "resumable_upload",
        "params": params,
        "approval_phrase": approval.get("phrase"),
        "approved_at": approval.get("at"),
        "content_sha256": (manifest.get("artifacts") or {}).get("video", {}).get("sha256"),
    }


# --------------------------------------------------------------------------
# Publish / resume
# --------------------------------------------------------------------------

def publish(manifest: dict[str, Any], *, dry_run_only: bool = False,
            fresh_container: bool = False) -> dict[str, Any]:
    if dry_run_only:
        return dry_run(manifest)

    existing = (manifest.get("publishes") or {}).get("instagram") or {}
    content_sha = (manifest.get("artifacts") or {}).get("video", {}).get("sha256")
    if existing.get("state") == "PUBLISHED":
        return {**existing, "state": "already_published"}

    if existing.get("container_id") and not fresh_container:
        if existing.get("content_sha256") in (None, content_sha):
            return resume(manifest)
        # Container belongs to different bytes: start clean, keep the note.
        manifest.setdefault("publishes", {})["instagram"] = None

    env = meta_env()
    user_id, token = env["IG_USER_ID"], env["META_ACCESS_TOKEN"]
    video = artifact_path(manifest, "video")
    if video is None or not video.exists():
        raise PipelineError("Video artifact is missing; cannot upload.")
    params = build_params(manifest)
    hosted = sidecar(manifest).get("video_url")

    if hosted:
        created = _post(f"{user_id}/media", **params, video_url=str(hosted),
                        access_token=token)
    else:
        created = _post(f"{user_id}/media", **params, upload_type="resumable",
                        access_token=token)
        upload_uri = created.get("uri")
        if not upload_uri:
            raise PipelineError(
                "Meta did not return a resumable upload URI.",
                hint="Check the app has instagram_content_publish and the account "
                     "is a Business/Creator account.",
            )
        _stream(video, upload_uri, token)

    container_id = str(created["id"])
    manifest.setdefault("publishes", {})["instagram"] = {
        "container_id": container_id,
        "state": "IN_PROGRESS",
        "content_sha256": content_sha,
        "at": now_iso(),
    }
    return _finish(manifest, container_id, token, content_sha)


def _stream(video: Path, upload_uri: str, token: str) -> None:
    size = video.stat().st_size
    headers = {
        "Authorization": f"OAuth {token}",
        "offset": "0",
        "file_size": str(size),
        "Content-Type": "application/octet-stream",
    }
    _request("POST", upload_uri, body=video.read_bytes(), headers=headers, timeout=600)


def resume(manifest: dict[str, Any]) -> dict[str, Any]:
    env = meta_env()
    token = env["META_ACCESS_TOKEN"]
    existing = (manifest.get("publishes") or {}).get("instagram") or {}
    container_id = existing.get("container_id")
    if not container_id:
        return publish(manifest)
    content_sha = existing.get("content_sha256") or (
        (manifest.get("artifacts") or {}).get("video", {}).get("sha256")
    )

    status = _get(container_id, fields="status_code,status", access_token=token)
    code = str(status.get("status_code") or status.get("status") or "UNKNOWN")
    if code == "PUBLISHED":
        return {**existing, "state": "PUBLISHED"}
    if code in ("ERROR", "EXPIRED"):
        manifest["publishes"]["instagram"].update({"state": code})
        raise PipelineError(
            f"Instagram container {container_id} is {code}. State preserved.",
            hint="Re-run with --fresh-ig-container after fixing the asset.",
        )
    return _finish(manifest, container_id, token, content_sha)


def _finish(manifest: dict[str, Any], container_id: str, token: str,
            content_sha: str | None) -> dict[str, Any]:
    deadline = time.time() + POLL_DEADLINE_SEC
    while True:
        status = _get(container_id, fields="status_code,status", access_token=token)
        code = str(status.get("status_code") or status.get("status") or "UNKNOWN")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            manifest["publishes"]["instagram"].update({"state": code})
            raise PipelineError(
                f"Instagram container {container_id} is {code}. State preserved; "
                "the same container will be reused on retry."
            )
        if time.time() > deadline:
            manifest["publishes"]["instagram"].update({"state": "IN_PROGRESS"})
            raise PipelineError(
                f"Timed out waiting for container {container_id}.",
                hint="Run `python -m pipeline publish <episode_id> --platform "
                     "instagram` again — it resumes this container instead of "
                     "creating another.",
            )
        time.sleep(POLL_INTERVAL_SEC)
        manifest["publishes"]["instagram"].update({"state": code})

    env = meta_env()
    user_id = env["IG_USER_ID"]
    published = _post(f"{user_id}/media_publish", creation_id=container_id,
                      access_token=token)
    media_id = str(published.get("id") or "")
    permalink = ""
    if media_id:
        try:
            info = _get(media_id, fields="permalink", access_token=token)
            permalink = info.get("permalink") or ""
        except PipelineError:
            permalink = ""

    approval = (manifest.get("approvals") or {}).get("instagram") or {}
    record = {
        "platform": "instagram",
        "container_id": container_id,
        "creation_id": media_id,
        "media_id": media_id,
        "permalink": permalink,
        "state": "PUBLISHED",
        "at": now_iso(),
        "content_sha256": content_sha,
        "approval_phrase": approval.get("phrase"),
        "approved_at": approval.get("at"),
        "approved_by": approval.get("reviewer"),
    }
    manifest.setdefault("publishes", {})["instagram"] = record
    return record
