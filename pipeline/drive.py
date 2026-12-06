"""Read-only Google Drive access for episode ingestion.

Deliberately *not* the official discovery client. The trust plane needs three
things the SDK hides: precise HTTP status handling (401/403/404/429), a
resumable ``Range`` download that appends to a ``.part`` file, and a
transport seam a test can replace without touching the network.

Auth is an installed-app OAuth flow with the ``drive.readonly`` scope only.
A token that can write is a token that can destroy the master render, so the
pipeline never asks for one.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from .core import (
    DRIVE_CLIENT_SECRET,
    DRIVE_READ_SCOPE,
    DRIVE_TOKEN,
    CRED_DIR,
    PipelineError,
    load_json,
    restrict,
    sha256_file,
)

FILES_URL = "https://www.googleapis.com/drive/v3/files"
MAX_ATTEMPTS = 4
CHUNK = 1 << 20
TIMEOUT = 60
RETRY_STATUS = {429, 500, 502, 503, 504}
RETRY_REASONS = {
    "rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded",
    "backendError", "internalError",
}


class DriveError(PipelineError):
    """A Drive operation refused or failed. Always actionable."""


@dataclass(frozen=True)
class DriveFile:
    id: str
    name: str
    size: int | None
    mime_type: str | None
    md5: str | None
    modified: str | None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> "DriveFile":
        size = raw.get("size")
        try:
            size = int(size) if size is not None else None
        except (TypeError, ValueError):
            size = None
        return cls(
            id=str(raw.get("id") or ""),
            name=str(raw.get("name") or ""),
            size=size,
            mime_type=raw.get("mimeType"),
            md5=raw.get("md5Checksum"),
            modified=raw.get("modifiedTime"),
        )


# --------------------------------------------------------------------------
# Credentials
# --------------------------------------------------------------------------

def _client_secret_path() -> Path:
    return DRIVE_CLIENT_SECRET


def auth(*, port: int = 0, open_browser: bool = True) -> Path:
    """Run the one-time installed-app OAuth flow and store a 0600 token."""
    secret = _client_secret_path()
    if not secret.exists():
        raise DriveError(
            f"No Google OAuth client at {secret}.",
            hint="Create a Desktop-app OAuth client with the Drive API enabled, "
                 "save the JSON there, and chmod 600 it. The pipeline never "
                 "collects a client secret through the terminal.",
        )
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:  # pragma: no cover - environment guard
        raise DriveError(
            "google-auth-oauthlib is not installed.",
            hint="pip install google-auth-oauthlib google-auth",
        ) from exc

    flow = InstalledAppFlow.from_client_secrets_file(str(secret), [DRIVE_READ_SCOPE])
    creds = flow.run_local_server(
        port=port,
        open_browser=open_browser,
        authorization_prompt_message="Open this URL to authorize read-only Drive access:\n{url}",
        success_message="CurioPuff Drive access granted. You can close this window.",
    )
    CRED_DIR.mkdir(parents=True, exist_ok=True)
    DRIVE_TOKEN.write_text(creds.to_json(), encoding="utf-8")
    restrict(DRIVE_TOKEN)
    return DRIVE_TOKEN


def credentials():
    """Load and, if needed, refresh the stored token."""
    if not DRIVE_TOKEN.exists():
        raise DriveError(
            f"No Drive token at {DRIVE_TOKEN}.",
            hint="Run: python -m pipeline auth drive",
        )
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
    except ImportError as exc:  # pragma: no cover - environment guard
        raise DriveError(
            "google-auth is not installed.",
            hint="pip install google-auth google-auth-oauthlib",
        ) from exc

    creds = Credentials.from_authorized_user_file(str(DRIVE_TOKEN), [DRIVE_READ_SCOPE])
    scopes = set(getattr(creds, "scopes", None) or [])
    if scopes and scopes != {DRIVE_READ_SCOPE}:
        raise DriveError(
            "the stored Drive token has broader access than read-only.",
            hint="Revoke it and run `python -m pipeline auth drive` again. Curio "
                 "never needs write access to the handoff folder.",
        )
    if creds.valid:
        return creds
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        DRIVE_TOKEN.write_text(creds.to_json(), encoding="utf-8")
        restrict(DRIVE_TOKEN)
        return creds
    raise DriveError(
        "Drive credentials are no longer valid.",
        hint="Run: python -m pipeline auth drive",
    )


def authorized_session():
    from google.auth.transport.requests import AuthorizedSession
    return AuthorizedSession(credentials())


# --------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------

class DriveClient:
    """Minimal read-only client over an injectable HTTP session."""

    def __init__(self, session: Any | None = None, *,
                 sleep=time.sleep, timeout: int = TIMEOUT):
        self._session = session
        self._sleep = sleep
        self._timeout = timeout

    # -- session ---------------------------------------------------------
    @property
    def session(self):
        if self._session is None:
            self._session = authorized_session()
        return self._session

    # -- listing ---------------------------------------------------------
    def list_folder(self, folder_id: str) -> list[DriveFile]:
        if not folder_id or "/" in folder_id or " " in folder_id:
            raise DriveError(
                f"{folder_id!r} is not a Drive folder id.",
                hint="Pass the id from the folder URL: .../folders/<id>",
            )
        files: list[DriveFile] = []
        page_token: str | None = None
        seen_tokens: set[str] = set()
        while True:
            params = {
                "q": f"'{folder_id}' in parents and trashed = false",
                "fields": "nextPageToken,files(id,name,size,mimeType,md5Checksum,modifiedTime)",
                "pageSize": "1000",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token
            data = self._get_json(FILES_URL, params, action=f"list folder {folder_id}")
            for raw in data.get("files") or []:
                files.append(DriveFile.from_api(raw))
            page_token = data.get("nextPageToken")
            if not page_token:
                break
            if page_token in seen_tokens:
                raise DriveError("Drive returned a repeating page token; aborting.")
            seen_tokens.add(page_token)
        return files

    # -- download --------------------------------------------------------
    def download(self, file_id: str, dest: Path, *,
                 expected_size: int | None = None) -> Path:
        """Download to ``dest`` atomically, resuming an existing ``.part``."""
        if not file_id:
            raise DriveError("download called with no file id")
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        url = f"{FILES_URL}/{file_id}"
        params = {"alt": "media", "supportsAllDrives": "true"}

        attempt = 0
        restarted = False
        while True:
            offset = part.stat().st_size if part.exists() else 0
            if expected_size is not None and offset > expected_size:
                part.unlink(missing_ok=True)
                offset = 0
            headers = {"Range": f"bytes={offset}-"} if offset else {}
            try:
                resp = self.session.get(
                    f"{url}?{urlencode(params)}",
                    headers=headers, stream=True, timeout=self._timeout,
                )
            except Exception as exc:  # noqa: BLE001 - transport boundary
                attempt += 1
                if attempt >= MAX_ATTEMPTS:
                    raise DriveError(
                        f"Drive connection failed for {file_id} after "
                        f"{attempt} attempts: {exc}",
                        hint="The .part file is kept; a retry resumes it.",
                    ) from exc
                self._sleep(min(2 ** attempt, 30))
                continue
            code = int(getattr(resp, "status_code", 0) or 0)

            if code == 416:
                if expected_size is not None and part.exists() \
                        and part.stat().st_size == expected_size:
                    break
                if restarted:
                    size = part.stat().st_size if part.exists() else 0
                    raise DriveError(
                        f"Download of {file_id} stopped at {size} of "
                        f"{expected_size} bytes; Drive refused the remaining "
                        "range twice, so the remote file may have changed size "
                        "mid-download.",
                        hint="The .part file is kept. Re-run the ingest; if Drive "
                             "still reports a different size, the package is "
                             "changing underneath the download.",
                    )
                part.unlink(missing_ok=True)
                restarted = True
                continue

            if code in (401, 404):
                raise self._status_error(code, resp, file_id)

            if code == 403 and _error_reason(resp) not in RETRY_REASONS:
                raise self._status_error(code, resp, file_id)

            if code in RETRY_STATUS or code == 403 or code >= 500:
                attempt += 1
                if attempt >= MAX_ATTEMPTS:
                    raise DriveError(
                        f"Drive kept failing for {file_id} (HTTP {code}) after "
                        f"{attempt} attempts.",
                        hint="Retry later; nothing was finalized.",
                    )
                self._sleep(min(2 ** attempt, 30))
                continue

            if code == 200:
                mode, offset = "wb", 0          # server ignored Range: restart
            elif code == 206:
                mode = "ab"
            else:
                raise DriveError(f"Unexpected HTTP {code} downloading {file_id}.")

            try:
                with open(part, mode) as fh:
                    for chunk in resp.iter_content(CHUNK):
                        if chunk:
                            fh.write(chunk)
                            offset += len(chunk)
                    fh.flush()
                    os.fsync(fh.fileno())
            except Exception as exc:  # noqa: BLE001 - transport boundary
                attempt += 1
                if attempt >= MAX_ATTEMPTS:
                    raise DriveError(
                        f"Download of {file_id} was interrupted after "
                        f"{attempt} attempts: {exc}",
                        hint="The .part file is kept; a retry resumes it.",
                    ) from exc
                self._sleep(min(2 ** attempt, 30))
                continue

            size = part.stat().st_size
            if expected_size is None or size == expected_size:
                break
            attempt += 1
            if attempt >= MAX_ATTEMPTS:
                raise DriveError(
                    f"Download of {file_id} stopped at {size} of {expected_size} "
                    f"bytes after {attempt} attempts.",
                    hint="The transfer is incomplete; the .part file is kept and "
                         "a retry will resume it.",
                )
            # Keep the partial file. The next iteration sends Range from its
            # current size, so a dropped connection resumes instead of
            # restarting a multi-megabyte download.
            self._sleep(min(2 ** attempt, 30))

        os.replace(part, dest)
        return dest

    # -- internals -------------------------------------------------------
    def _get_json(self, url: str, params: dict[str, str], *, action: str) -> dict[str, Any]:
        attempt = 0
        while True:
            try:
                resp = self.session.get(url, params=params, timeout=self._timeout)
            except Exception as exc:  # noqa: BLE001 - transport boundary
                attempt += 1
                if attempt >= MAX_ATTEMPTS:
                    raise DriveError(
                        f"Drive connection failed while trying to {action}: {exc}"
                    ) from exc
                self._sleep(min(2 ** attempt, 30))
                continue
            code = int(getattr(resp, "status_code", 0) or 0)
            if code == 200:
                try:
                    return resp.json() or {}
                except Exception as exc:  # noqa: BLE001 - transport boundary
                    raise DriveError(f"Drive returned non-JSON while trying to {action}.") from exc
            if code in (401, 404):
                raise self._status_error(code, resp, action)
            if code == 403 and _error_reason(resp) not in RETRY_REASONS:
                raise self._status_error(code, resp, action)
            attempt += 1
            if attempt >= MAX_ATTEMPTS:
                raise DriveError(f"Drive HTTP {code} while trying to {action}.")
            self._sleep(min(2 ** attempt, 30))

    def _status_error(self, code: int, resp: Any, subject: str) -> DriveError:
        detail = _error_reason(resp)
        if code == 401:
            return DriveError(
                f"Drive rejected the credentials (401) for {subject}.",
                hint="The token expired or was revoked: python -m pipeline auth drive",
            )
        if code == 403:
            if detail in RETRY_REASONS:
                return DriveError(
                    f"Drive rate-limited the request (403 {detail}) for {subject}.",
                    hint="Retry later. Nothing was finalized.",
                )
            return DriveError(
                f"Drive denied access (403{(' ' + detail) if detail else ''}) to {subject}.",
                hint="The folder is private. Share it with the account that ran "
                     "`auth drive`, or use that account. Curio never asks for "
                     "broader access.",
            )
        return DriveError(
            f"Drive could not find {subject} (404).",
            hint="Check the folder id, or whether the file was moved to trash.",
        )


def _error_reason(resp: Any) -> str | None:
    try:
        body = resp.json() or {}
    except Exception:  # noqa: BLE001 - transport boundary
        return None
    errors = ((body.get("error") or {}).get("errors") or [])
    if errors and isinstance(errors, list):
        reason = errors[0].get("reason")
        return str(reason) if reason else None
    message = (body.get("error") or {}).get("message")
    return str(message)[:120] if message else None


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def local_sha256(path: Path) -> str:
    return sha256_file(path)


def looks_like_drive_id(value: str) -> bool:
    """A conservative shape check. The API remains the authority."""
    return bool(value) and all(c.isalnum() or c in "-_" for c in value)
