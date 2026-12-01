"""Append-only ledger.

One JSON object per line. There is no update and no delete operation, and
there is no code path that rewrites the file — that is the whole point. If a
publish is in doubt, the ledger is the record, not a mutable JSON blob.

Every event carries an *idempotency key*. Before doing anything with an
external side effect, callers ask :func:`has` and refuse to continue if the
key is present. That makes a double upload structurally impossible rather
than a documented intention.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterable

from .core import LEDGER_PATH, PipelineError, load_json, now_iso, save_json, sha256_json


def idempotency_key(episode_id: str, event: str, platform: str | None, content_sha256: str) -> str:
    """Stable identity for a side effect.

    ``ep03:youtube_publish:<hash>`` means: this exact episode, this exact
    platform, this exact video content. Re-render -> new hash -> new key.
    """
    parts = [episode_id, event]
    if platform:
        parts.append(platform)
    parts.append(content_sha256[:32])
    return ":".join(parts)


def read(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or LEDGER_PATH
    if not p.exists():
        return []
    events: list[dict[str, Any]] = []
    for lineno, raw in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        raw = raw.strip()
        if not raw:
            continue
        try:
            events.append(json.loads(raw))
        except json.JSONDecodeError as exc:
            raise PipelineError(
                f"{p} line {lineno} is corrupt: {exc.msg}",
                hint="The ledger is append-only history. Restore it from git or a backup.",
            ) from exc
    return events


def has(key: str, path: Path | None = None) -> dict[str, Any] | None:
    """Return the event that owns ``key``, or None."""
    for event in read(path):
        if event.get("idempotency_key") == key:
            return event
    return None


def append(event: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    p = path or LEDGER_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    record = {"ts": now_iso(), **event}
    # fsync the line so a crash cannot reorder or drop history.
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    return record


def commit(event: dict[str, Any], *, path: Path | None = None) -> dict[str, Any]:
    """Append, refusing if the idempotency key was already used."""
    key = event.get("idempotency_key")
    if not key:
        raise PipelineError("Refusing to write a ledger event with no idempotency_key.")
    prior = has(key, path)
    if prior is not None:
        raise PipelineError(
            f"Refusing to repeat a side effect already recorded at {prior.get('ts')} "
            f"({key}). Nothing was changed.",
            hint="If this is genuinely a new attempt, the content hash must differ.",
        )
    return append(event, path)


def for_episode(episode_id: str, path: Path | None = None) -> list[dict[str, Any]]:
    return [e for e in read(path) if e.get("episode_id") == episode_id]


def verify_chain(events: Iterable[dict[str, Any]] | None = None,
                 path: Path | None = None) -> list[str]:
    """Sanity-check the ledger: every event needs the minimum shape."""
    problems: list[str] = []
    for i, event in enumerate(events if events is not None else read(path), 1):
        if not event.get("ts"):
            problems.append(f"line {i}: missing ts")
        if not event.get("event"):
            problems.append(f"line {i}: missing event")
        if not event.get("episode_id"):
            problems.append(f"line {i}: missing episode_id")
        if not event.get("idempotency_key"):
            problems.append(f"line {i}: missing idempotency_key")
    return problems


def import_legacy(source: Path, *, path: Path | None = None,
                  dry_run: bool = False) -> int:
    """One-shot, read-only import of AutoMake's publish audit log.

    Never modifies the source. Skips anything already present by key.
    Returns the number of events added.
    """
    p = path or LEDGER_PATH
    if not source.exists():
        return 0
    added = 0
    for raw in source.read_text(encoding="utf-8").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            old = json.loads(raw)
        except json.JSONDecodeError:
            continue
        episode_id = str(old.get("project") or old.get("episode_id") or "unknown").split("/")[-1]
        platform = old.get("platform")
        name = f"legacy_{old.get('action') or 'publish'}"
        content = old.get("file_sha256") or sha256_json(old)[:32]
        event = {
            "event": name,
            "episode_id": episode_id,
            "platform": platform,
            "content_sha256": content,
            "idempotency_key": idempotency_key(episode_id, name, platform, content),
            "legacy": old,
            "source": str(source),
        }
        if has(event["idempotency_key"], p):
            continue
        if not dry_run:
            append(event, p)
        added += 1
    return added
