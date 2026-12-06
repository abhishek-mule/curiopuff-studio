"""Least-scope Drive audio upload, isolated from read-only ingestion OAuth."""
from __future__ import annotations

import mimetypes
import hashlib
import re
from pathlib import Path
from typing import Any

from .core import DRIVE_FILE_SCOPE, DRIVE_UPLOAD_CLIENT_SECRET, DRIVE_UPLOAD_TOKEN, PipelineError, restrict


def auth(*, port: int = 0, open_browser: bool = True) -> Path:
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise PipelineError("Google OAuth libraries are missing.", hint="Install requirements.txt.") from exc
    if not DRIVE_UPLOAD_CLIENT_SECRET.exists():
        raise PipelineError(f"Upload OAuth client not found: {DRIVE_UPLOAD_CLIENT_SECRET}", hint="Create a Desktop OAuth client and store it at this path with mode 0600.")
    flow = InstalledAppFlow.from_client_secrets_file(str(DRIVE_UPLOAD_CLIENT_SECRET), [DRIVE_FILE_SCOPE])
    creds = flow.run_local_server(port=port, open_browser=open_browser, prompt="consent")
    DRIVE_UPLOAD_TOKEN.parent.mkdir(parents=True, exist_ok=True)
    DRIVE_UPLOAD_TOKEN.write_text(creds.to_json(), encoding="utf-8")
    restrict(DRIVE_UPLOAD_TOKEN)
    return DRIVE_UPLOAD_TOKEN


def _service():
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
    except ImportError as exc:
        raise PipelineError("Google Drive client libraries are missing.", hint="Install requirements.txt.") from exc
    if not DRIVE_UPLOAD_TOKEN.exists():
        raise PipelineError("Drive upload token is missing.", hint="Run `python -m pipeline auth drive-upload`.")
    creds = Credentials.from_authorized_user_file(str(DRIVE_UPLOAD_TOKEN), [DRIVE_FILE_SCOPE])
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        DRIVE_UPLOAD_TOKEN.write_text(creds.to_json(), encoding="utf-8")
        restrict(DRIVE_UPLOAD_TOKEN)
    if not creds.valid or DRIVE_FILE_SCOPE not in (creds.scopes or []):
        raise PipelineError("Drive upload token is invalid or lacks the drive.file scope.")
    return build("drive", "v3", credentials=creds, cache_discovery=False), MediaFileUpload


def create_handoff_folder(name: str = "CurioPuff Arena Handoff") -> dict[str, Any]:
    """Create or find this app-owned handoff folder in My Drive."""
    service, _ = _service()
    escaped = name.replace("'", "\\'")
    found = service.files().list(q=f"name = '{escaped}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false", fields="files(id,name,webViewLink)", pageSize=20).execute().get("files", [])
    for folder in found:
        if folder.get("name") == name:
            return folder
    return service.files().create(body={"name": name, "mimeType": "application/vnd.google-apps.folder", "appProperties": {"curiopuff_role": "arena_handoff"}}, fields="id,name,webViewLink").execute()


def upload_file(path: Path, folder_id: str, *, name: str, mime_type: str | None = None, description: str = "") -> dict[str, Any]:
    if not path.is_file() or path.stat().st_size == 0:
        raise PipelineError(f"Cannot upload missing or empty file: {path}")
    if not folder_id or not re.fullmatch(r"[A-Za-z0-9_-]+", folder_id):
        raise PipelineError("A valid Drive folder ID is required.")
    service, MediaFileUpload = _service()
    mime = mime_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
    # Stable names include the content hash at the caller, so retries do not
    # create another object with a different identity.
    qname = name.replace("'", "\\'")
    matches = service.files().list(q=f"'{folder_id}' in parents and name = '{qname}' and trashed = false", fields="files(id,name,size,md5Checksum,webViewLink)", pageSize=10, supportsAllDrives=True, includeItemsFromAllDrives=True).execute().get("files", [])
    if matches:
        existing = matches[0]
        digest = hashlib.md5(path.read_bytes()).hexdigest()
        if int(existing.get("size") or -1) == path.stat().st_size and existing.get("md5Checksum") == digest:
            return existing
        raise PipelineError(f"Drive already contains {name} with a different size; refusing to replace it.")
    metadata = {"name": name, "mimeType": mime, "description": description, "parents": [folder_id], "appProperties": {"curiopuff_role": "narration"}}
    media = MediaFileUpload(str(path), mimetype=mime, resumable=True, chunksize=8 * 1024 * 1024)
    try:
        return service.files().create(body=metadata, media_body=media, fields="id,name,size,md5Checksum,webViewLink", supportsAllDrives=True).execute()
    except Exception as exc:
        raise PipelineError(f"Drive upload failed for {name}: {exc}", hint="The source WAV remains local; retry after checking Drive access.") from exc
