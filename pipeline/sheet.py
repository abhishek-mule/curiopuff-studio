"""Topic sheet access (``topics/topics.xlsx``).

The sheet is the intake queue, not the system of record. The manifest is.
This module reads the sheet and writes back *status* — nothing else.

The sheet is a binary blob, so it can never be part of the trust chain: we
read it for the source list and write status, but approvals and publishes are
recorded in the manifest and the ledger.
"""
from __future__ import annotations

from pathlib import Path
import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

from .core import TOPICS_XLSX, PipelineError, assert_not_frozen, is_frozen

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
    #: A render that arrived from outside the intake queue. It is never
    #: selected by ``next_pending`` and never produced locally.
    "out_of_band",
)

#: The durable marker. It lives on the sheet row and on the manifest, so a
#: priority change or a manual status edit cannot make the episode producible.
OUT_OF_BAND = "out_of_band"

#: Manifest state -> sheet status. One direction only; the sheet never
#: downgrades an episode that the manifest says is published.
#:
#: ``approved`` is deliberately absent: approval is platform-scoped, so the
#: projection is computed in ``cli._sheet_status`` from ``approvals``. A
#: single mapping here could only ever be wrong for one of the platforms.
STATE_TO_STATUS = {
    "planned": "pending",
    "briefed": "brief_ready",
    "rendering": "rendering",
    "rendered": "render_complete",
    "validated": "downloaded",
    "review_ready": "needs_review",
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


def is_out_of_band(episode_id: str, path: Path | None = None) -> bool:
    """True when the sheet says this episode did not come from the queue."""
    record = row(episode_id, path)
    return bool(record and record.get("status") == OUT_OF_BAND)


def _queue_eligible(record: dict[str, Any]) -> bool:
    """A row can be produced only when the queue and the manifest allow it.

    The sheet status alone is not enough. An ingested manifest carries
    ``intake: "out_of_band"``; a manual edit of the status cell back to
    ``pending`` must not make it selectable again. Frozen history is excluded
    for the same reason.
    """
    if record.get("status") != "pending":
        return False
    if not str(record.get("topic") or "").strip() or not record.get("_sources"):
        return False
    episode_id = str(record.get("episode_id") or "")
    if not episode_id or is_frozen(episode_id):
        return False

    # Imported lazily: manifest imports states/core, and the sheet must stay
    # importable on its own for status projections.
    from . import manifest as mf

    if mf.manifest_path(episode_id).exists():
        doc = mf.load(episode_id)
        if doc.get("intake") == OUT_OF_BAND:
            return False
    return True


def next_pending(path: Path | None = None) -> dict[str, Any] | None:
    """Highest-priority pending row. Ties return the first, and the caller is
    expected to ask the operator when two rows share the top priority."""
    all_rows = rows(path)
    duplicates = {id(row) for left, right, _ in duplicate_pairs(all_rows) for row in (left, right)}
    pending = [r for r in all_rows if id(r) not in duplicates and _queue_eligible(r)]
    if not pending:
        return None
    pending.sort(key=lambda r: (r["_priority"], r["episode_id"]))
    return pending[0]


def top_priority_ties(path: Path | None = None) -> list[dict[str, Any]]:
    all_rows = rows(path)
    duplicates = {id(row) for left, right, _ in duplicate_pairs(all_rows) for row in (left, right)}
    pending = [r for r in all_rows if id(r) not in duplicates and _queue_eligible(r)]
    if not pending:
        return []
    best = min(r["_priority"] for r in pending)
    return [r for r in pending if r["_priority"] == best]


def _topic_key(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return re.sub(r"[^\w]+", "", text, flags=re.UNICODE)


def duplicate_pairs(records: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any], str]]:
    """Find obvious exact/near duplicate topics across the whole queue/history."""
    found: list[tuple[dict[str, Any], dict[str, Any], str]] = []
    for i, left in enumerate(records):
        ltopic = _topic_key(left.get("topic"))
        ltitle = _topic_key(left.get("working_title"))
        for right in records[i + 1:]:
            rtopic = _topic_key(right.get("topic"))
            rtitle = _topic_key(right.get("working_title"))
            topic_score = SequenceMatcher(None, ltopic, rtopic).ratio() if ltopic and rtopic else 0
            title_score = SequenceMatcher(None, ltitle, rtitle).ratio() if ltitle and rtitle else 0
            if (ltopic and ltopic == rtopic) or topic_score >= 0.92 or (ltitle and ltitle == rtitle) or title_score >= 0.96:
                found.append((left, right, f"topic similarity {topic_score:.0%}; title similarity {title_score:.0%}"))
    return found


def set_status(episode_id: str, status: str, *, note: str | None = None,
               path: Path | None = None) -> bool:
    assert_not_frozen(episode_id, action="update the sheet row for")
    if status not in STATUSES:
        raise PipelineError(
            f"Unknown sheet status {status!r}.",
            hint="Allowed: " + ", ".join(STATUSES),
        )
    wb, ws, header = _load(path)
    col_status = header.index("status") + 1
    col_notes = header.index("notes") + 1
    queue_statuses = {
        "pending", "brief_ready", "sent_to_arena", "rendering",
        "render_complete", "downloaded", "produced",
    }
    for i, record in enumerate(rows(path), start=2):
        if record["episode_id"] != episode_id:
            continue
        if record.get("status") == OUT_OF_BAND and status in queue_statuses:
            raise PipelineError(
                f"{episode_id} is out_of_band and cannot be moved back to {status!r}.",
                hint="It is an external render. Ingesting it again is a new hash, "
                     "not a queue item; there is no queue-status override.",
            )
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
