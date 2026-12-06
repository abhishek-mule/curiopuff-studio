"""Minimal Telegram polling bot for private YouTube review/schedule commands.

Publishing is never automatic: schedules produce a reminder, and an authorised
human must send `/publish EPISODE_ID PUBLISH` at run time.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from . import manifest as mf
from .core import REPO_ROOT, STATE_DIR, PipelineError, load_json, save_json

ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
HELP = "Commands: /status | /review EPISODE_ID | /approve EPISODE_ID APPROVE YOUTUBE PRIVATE | /schedule EPISODE_ID 2026-12-10T18:30:00+05:30 | /publish EPISODE_ID PUBLISH"


def _config() -> tuple[str, int]:
    env_file = Path(os.environ.get("CURIO_TELEGRAM_ENV", "~/.config/curiopuff/telegram.env")).expanduser()
    if env_file.exists():
        if os.name == "posix" and env_file.stat().st_mode & 0o077:
            raise PipelineError(f"Telegram credential file permissions are too broad: {env_file}", hint="Run chmod 600 on the file.")
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() in {"TELEGRAM_BOT_TOKEN", "TELEGRAM_ALLOWED_USER_ID"}:
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    user = os.getenv("TELEGRAM_ALLOWED_USER_ID", "").strip()
    if not token or not user.isdigit():
        raise PipelineError("Telegram bot setup is incomplete.", hint=f"Set TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_USER_ID in {env_file} (0600).")
    return token, int(user)


def _api(token: str, method: str, payload: dict[str, Any]) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=40) as response:
            body = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise PipelineError(f"Telegram API request failed: {exc}") from exc
    if not body.get("ok"):
        raise PipelineError(f"Telegram API rejected {method}: {body.get('description', 'unknown error')}")
    return body


def _reply(token: str, chat_id: int, text: str) -> None:
    _api(token, "sendMessage", {"chat_id": chat_id, "text": text[:4000]})


def _run_cli(args: list[str]) -> str:
    try:
        result = subprocess.run([sys.executable, "-m", "pipeline", *args], cwd=REPO_ROOT, text=True, capture_output=True, timeout=900)
    except subprocess.TimeoutExpired:
        return "Command timed out after 15 minutes. Check `python -m pipeline status` before retrying."
    output = (result.stdout + "\n" + result.stderr).strip()
    if result.returncode:
        return f"Command blocked (exit {result.returncode}):\n{output[-3000:]}"
    return output[-3000:] or "Done."


def _schedule_path() -> Path:
    return STATE_DIR / "telegram_schedules.json"


def _current_sha(episode_id: str) -> str:
    doc = mf.load(episode_id)
    approval = (doc.get("approvals") or {}).get("youtube") or {}
    current = ((doc.get("artifacts") or {}).get("video") or {}).get("sha256") or ""
    if doc.get("state") != "approved" or approval.get("content_sha256") != current or not current:
        raise PipelineError("Episode does not have a current YouTube-private approval bound to its video hash.")
    return current


def _handle(token: str, chat_id: int, text: str) -> None:
    parts = text.strip().split()
    if not parts:
        return
    command = parts[0].split("@", 1)[0].lower()
    if command in ("/start", "/help"):
        _reply(token, chat_id, HELP)
        return
    if command == "/status":
        _reply(token, chat_id, _run_cli(["status"]))
        return
    if command == "/review" and len(parts) == 2 and ID_RE.fullmatch(parts[1]):
        _reply(token, chat_id, _run_cli(["review", parts[1]]))
        return
    if command == "/approve" and len(parts) == 5 and ID_RE.fullmatch(parts[1]):
        if " ".join(parts[2:]) != "APPROVE YOUTUBE PRIVATE":
            _reply(token, chat_id, "Approval refused. Use the exact phrase: APPROVE YOUTUBE PRIVATE")
            return
        _reply(token, chat_id, _run_cli(["approve", parts[1], "--phrase", "APPROVE YOUTUBE PRIVATE", "--reviewer", f"telegram:{chat_id}"]))
        return
    if command == "/schedule" and len(parts) == 3 and ID_RE.fullmatch(parts[1]):
        try:
            due = dt.datetime.fromisoformat(parts[2])
            if due.tzinfo is None or due <= dt.datetime.now(dt.timezone.utc):
                raise ValueError("schedule time must include a timezone and be in the future")
            sha = _current_sha(parts[1])
            path = _schedule_path()
            rows = load_json(path, []) or []
            rows = [r for r in rows if not (r.get("episode_id") == parts[1] and r.get("status") in {"scheduled", "reminded"})]
            rows.append({"episode_id": parts[1], "content_sha256": sha, "due_utc": due.astimezone(dt.timezone.utc).isoformat(), "status": "scheduled", "created_at": dt.datetime.now(dt.timezone.utc).isoformat()})
            save_json(path, rows)
            _reply(token, chat_id, f"Reminder scheduled for {due.isoformat()}. At that time I will ask you to send `/publish {parts[1]} PUBLISH`. No upload happens automatically.")
        except (ValueError, PipelineError) as exc:
            _reply(token, chat_id, str(exc))
        return
    if command == "/publish" and len(parts) == 3 and ID_RE.fullmatch(parts[1]) and parts[2] == "PUBLISH":
        _reply(token, chat_id, _run_cli(["publish", parts[1], "--platform", "youtube", "--confirm", "PUBLISH"]))
        return
    _reply(token, chat_id, HELP)


def run() -> None:
    token, allowed_user = _config()
    lock = STATE_DIR / "telegram-bot.lock"
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        try:
            old_pid = int(lock.read_text(encoding="ascii").strip())
            os.kill(old_pid, 0)
        except (ValueError, ProcessLookupError, FileNotFoundError):
            lock.unlink(missing_ok=True)
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except PermissionError:
            raise PipelineError("Telegram bot already appears to be running.")
        else:
            raise PipelineError("Telegram bot already appears to be running.")
    os.write(fd, str(os.getpid()).encode("ascii"))
    os.close(fd)
    # Drop Telegram updates that predate this process start. In particular, a
    # stale queued `/publish` must never replay after a restart.
    recent = _api(token, "getUpdates", {"offset": -1, "timeout": 0, "allowed_updates": json.dumps(["message"])})
    offset = max((int(u.get("update_id", 0)) + 1 for u in recent.get("result", [])), default=0)
    try:
        while True:
            try:
                # Due time only creates a reminder; publish still needs a new
                # human command and all normal pipeline gates.
                schedules = load_json(_schedule_path(), []) or []
                now = dt.datetime.now(dt.timezone.utc)
                dirty = False
                for job in schedules:
                    if job.get("status") != "scheduled" or dt.datetime.fromisoformat(job["due_utc"]) > now:
                        continue
                    job["status"] = "reminded"
                    dirty = True
                    try:
                        current = _current_sha(job["episode_id"])
                        if current != job["content_sha256"]:
                            _reply(token, allowed_user, f"Schedule cancelled for {job['episode_id']}: approved video hash changed.")
                        else:
                            _reply(token, allowed_user, f"Scheduled publish is due for {job['episode_id']}. Review if needed, then send `/publish {job['episode_id']} PUBLISH` to upload privately.")
                    except PipelineError as exc:
                        _reply(token, allowed_user, f"Schedule blocked for {job['episode_id']}: {exc}")
                if dirty:
                    save_json(_schedule_path(), schedules)
                updates = _api(token, "getUpdates", {"offset": offset, "timeout": 30, "allowed_updates": json.dumps(["message"])})
                for update in updates.get("result", []):
                    offset = max(offset, int(update.get("update_id", 0)) + 1)
                    message = update.get("message") or {}
                    sender = (message.get("from") or {}).get("id")
                    chat = (message.get("chat") or {}).get("id")
                    if sender != allowed_user or chat != allowed_user:
                        continue
                    _handle(token, allowed_user, str(message.get("text") or ""))
            except PipelineError:
                time.sleep(5)
    finally:
        lock.unlink(missing_ok=True)
