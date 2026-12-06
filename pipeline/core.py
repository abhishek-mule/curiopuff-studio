"""Shared primitives: paths, time, hashing, atomic JSON, and errors.

Deliberately dependency-free. Everything here is pure stdlib so the gate can
run on a bare machine with no network and no third-party packages.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

# pipeline/core.py -> pipeline/ -> repo root
REPO_ROOT = Path(__file__).resolve().parents[1]


def _path_env(name: str, default: Path) -> Path:
    """Every root is overridable so the whole pipeline can run in a sandbox."""
    raw = os.environ.get(name)
    return Path(raw).expanduser().resolve() if raw else default


EPISODES_DIR = _path_env("CURIOPUFF_EPISODES_DIR", REPO_ROOT / "episodes")
TOPICS_XLSX = _path_env("CURIOPUFF_TOPICS_XLSX", REPO_ROOT / "topics" / "topics.xlsx")
STATE_DIR = _path_env("CURIOPUFF_STATE_DIR", REPO_ROOT / "state")
LEDGER_PATH = STATE_DIR / "ledger.jsonl"
BRAND_DIR = _path_env("CURIOPUFF_BRAND_DIR", REPO_ROOT / "brand")

#: Where downloads are assembled before anything is promoted into an episode.
STAGING_DIR = STATE_DIR / "staging"
#: Durable ingestion reports. One directory per episode, never rewritten.
INGEST_DIR = STATE_DIR / "ingest"
#: Read-only bootstrap inspection. Nothing here is an episode or a queue item.
INSPECT_DIR = STATE_DIR / "inspect"

# Credentials never live in this repo, never enter git, never get logged.
CRED_DIR = Path(os.environ.get("CURIOPUFF_CRED_DIR", "~/.config/curiopuff")).expanduser()
YOUTUBE_CLIENT_SECRET = CRED_DIR / "youtube_client_secret.json"
YOUTUBE_TOKEN = CRED_DIR / "youtube_token.json"
META_ENV = CRED_DIR / "meta.env"
DRIVE_CLIENT_SECRET = CRED_DIR / "drive_client_secret.json"
DRIVE_TOKEN = CRED_DIR / "drive_token.json"
DRIVE_UPLOAD_CLIENT_SECRET = CRED_DIR / "drive_upload_client_secret.json"
DRIVE_UPLOAD_TOKEN = CRED_DIR / "drive_upload_token.json"

YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"

#: Read-only. Ingestion must never be able to modify a Drive file.
DRIVE_READ_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"

#: Episodes 1-3 are published history. Nothing in this pipeline may rewrite
#: them: no re-ingest, no re-approval, no re-publish, no re-render.
FROZEN_EPISODE_PREFIXES = ("ep01_", "ep02_", "ep03_")


def is_frozen(episode_id: str) -> bool:
    return str(episode_id).startswith(FROZEN_EPISODE_PREFIXES)


def assert_not_frozen(episode_id: str, *, action: str = "modify") -> None:
    """Refuse any write path that touches a frozen episode."""
    if is_frozen(episode_id):
        raise PipelineError(
            f"Refusing to {action} frozen episode {episode_id!r}.",
            hint="EP01-EP03 are published history. There is no maintenance flag; "
                 "a frozen episode can only be changed by a dedicated, reviewed "
                 "workspace that operates on an explicit copy.",
        )


class PipelineError(Exception):
    """A user-facing, expected failure. Printed without a traceback."""

    def __init__(self, message: str, *, hint: str | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.message


class GateBlocked(PipelineError):
    """The trust plane refused. Carries the individual failed checks."""

    def __init__(self, message: str, *, checks: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.checks = checks or []

    def failures(self) -> list[dict[str, Any]]:
        return [c for c in self.checks if not c.get("ok")]


# --------------------------------------------------------------------------
# Time
# --------------------------------------------------------------------------

def now_iso() -> str:
    """UTC, second precision, always with an explicit offset."""
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def today() -> str:
    return dt.datetime.now(dt.timezone.utc).date().isoformat()


# --------------------------------------------------------------------------
# Hashing
# --------------------------------------------------------------------------

def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_json(value: Any) -> str:
    """Stable hash of a JSON-able value (sorted keys, no whitespace drift)."""
    blob = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256_bytes(blob.encode("utf-8"))


# --------------------------------------------------------------------------
# JSON I/O
# --------------------------------------------------------------------------

def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PipelineError(
            f"{path} is not valid JSON (line {exc.lineno}, col {exc.colno}): {exc.msg}",
            hint="Fix or restore the file; the pipeline will not guess at corrupt state.",
        ) from exc


def save_json(path: Path, data: Any) -> None:
    """Write JSON atomically so a crash can never leave half a file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False, sort_keys=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def restrict(path: Path) -> None:
    """Best-effort 0600 for anything secret-adjacent."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


# --------------------------------------------------------------------------
# Slugs
# --------------------------------------------------------------------------

def slugify(text: str, limit: int = 60) -> str:
    import re

    s = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return s[:limit] or "episode"
