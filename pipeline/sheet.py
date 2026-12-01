"""Topic sheet access (``topics/topics.xlsx``).

The sheet is the intake queue, not the system of record. The manifest is.
This module reads the sheet and writes back *status* — nothing else.

The sheet is a binary blob, so it can never be part of the trust chain: we
read it for the source list and write status, but approvals and publishes are
recorded in the manifest and the ledger.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .core import TOPICS_XLSX, PipelineError

REQUIRED_COLUMNS = (
    "episode_id", "topic", "working_title", "key_points",
    "sources", "status", "priority", "notes",
)

#: Status vocabulary shared with the sheet and .opencode commands.
STATUSES = (
    "pending", "brief_ready", "sent_to_arena", "rendering", "render_complete",
    "downloaded", "needs_review", "approved_youtube_private", "approved_instagram",
    "approved_both", "published_youtube_private", "published_instagram",
    "published_both", "failed", "blocked", "produced",
)

#: Manifest state -> sheet status. One direction only; the sheet never
#: downgrades an episode that the manifest says is published.
STATE_TO_STATUS = {
    "planned": "pending",
    "briefed": "brief_ready",
    "rendering": "rendering",
    "rendered": "render_complete",
    "validated": "downloaded",
    "review_ready": "needs_review",
    "approved": "needs_review",
    "published": "published_both",
    "blocked": "blocked",
    "failed": "failed",
}


def _openpyxl():
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover - environment guard
        raise PipelineError(
            "openpyxl is required to read topics.xlsx.",
            hint="pip install openpyxl",
        ) from exc
    return openpyxl


def _load(path: Path | None = None):
    openpyxl = _openpyxl()
    p = path or TOPICS_XLSX
    if not p.exists():
        raise PipelineError(
            f"Topic sheet not found at {p}.",
            hint="Run `python3 scripts/init_topics.py` to create it.",
        )
    wb = openpyxl.load_workbook(p)
    ws = wb.active
    header = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise PipelineError(
            f"Topic sheet is missing columns: {', '.join(missing)}.",
            hint="See topics/schema.md for the required layout.",
        )
    return wb, ws, header


def rows(path: Path | None = None) -> list[dict[str, Any]]:
    _, ws, header = _load(path)
    out: list[dict[str, Any]] = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row is None or all(v is None or str(v).strip() == "" for v in row):
            continue
        record = {col: (row[i] if i < len(row) else None) for i, col in enumerate(header)}
        record["_sheet_row"] = len(out) + 2
        record["episode_id"] = str(record.get("episode_id") or "").strip()
        record["status"] = str(record.get("status") or "").strip().lower()
        record["_priority"] = _as_int(record.get("priority"))
        record["_sources"] = _as_list(record.get("sources"))
        record["_key_points"] = _as_list(record.get("key_points"))
        out.append(record)
    return out


def _as_int(value: Any) -> int:
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return 999


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    text = str(value)
    for sep in ("\n", ";", "|"):
        if sep in text:
            return [part.strip() for part in text.split(sep) if part.strip()]
    return [text.strip()] if text.strip() else []


def row(episode_id: str, path: Path | None = None) -> dict[str, Any] | None:
    for record in rows(path):
        if record["episode_id"] == episode_id:
            return record
    return None


def next_pending(path: Path | None = None) -> dict[str, Any] | None:
    """Highest-priority pending row. Ties return the first, and the caller is
    expected to ask the operator when two rows share the top priority."""
    pending = [r for r in rows(path) if r["status"] == "pending"]
    if not pending:
        return None
    pending.sort(key=lambda r: (r["_priority"], r["episode_id"]))
    return pending[0]


def top_priority_ties(path: Path | None = None) -> list[dict[str, Any]]:
    pending = [r for r in rows(path) if r["status"] == "pending"]
    if not pending:
        return []
    best = min(r["_priority"] for r in pending)
    return [r for r in pending if r["_priority"] == best]


def set_status(episode_id: str, status: str, *, note: str | None = None,
               path: Path | None = None) -> bool:
    if status not in STATUSES:
        raise PipelineError(
            f"Unknown sheet status {status!r}.",
            hint="Allowed: " + ", ".join(STATUSES),
        )
    wb, ws, header = _load(path)
    col_status = header.index("status") + 1
    col_notes = header.index("notes") + 1
    for i, record in enumerate(rows(path), start=2):
        if record["episode_id"] != episode_id:
            continue
        ws.cell(row=i, column=col_status, value=status)
        if note:
            existing = ws.cell(row=i, column=col_notes).value
            combined = f"{existing}\n{note}" if existing else note
            ws.cell(row=i, column=col_notes, value=combined)
        wb.save(path or TOPICS_XLSX)
        return True
    return False


def source_in_sheet(episode_id: str, source: str, path: Path | None = None) -> bool:
    """True when ``source`` is listed in this episode's sheet row."""
    record = row(episode_id, path)
    if record is None:
        return False
    target = _normalise_url(source)
    return any(_normalise_url(s) == target for s in record["_sources"])


def _normalise_url(url: str) -> str:
    text = str(url).strip().lower()
    for prefix in ("https://", "http://"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    if text.startswith("www."):
        text = text[4:]
    return text.rstrip("/").split("?")[0]
