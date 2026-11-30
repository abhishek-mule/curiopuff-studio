#!/usr/bin/env python3
"""Create topics/topics.xlsx with the canonical schema (idempotent)."""
from pathlib import Path

import openpyxl

COLUMNS = [
    "episode_id",
    "topic",
    "working_title",
    "key_points",
    "sources",
    "status",
    "priority",
    "notes",
]

SEED_ROWS = [
    ["ep02_example", "", "", "", "", "pending", 1, "First live run candidate (YouTube private only)."],
    ["ep03_example", "", "", "", "", "pending", 2, "Second run candidate."],
]

DEST = Path(__file__).resolve().parent.parent / "topics" / "topics.xlsx"


def main() -> None:
    if DEST.exists():
        print(f"already exists: {DEST}")
        return
    DEST.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "topics"
    ws.append(COLUMNS)
    for row in SEED_ROWS:
        ws.append(row)
    for col, width in zip(COLUMNS, (16, 40, 40, 50, 60, 22, 9, 40)):
        ws.column_dimensions[openpyxl.utils.get_column_letter(COLUMNS.index(col) + 1)].width = width
    wb.save(DEST)
    print(f"created {DEST}")


if __name__ == "__main__":
    main()
