---
description: Check the environment, the studio link, brand drift, and ledger integrity
---

Read-only. Zero network calls.

```bash
python -m pipeline doctor
```

Print every line, including warnings. Interpret the failures:

| Check | Meaning | Fix |
| --- | --- | --- |
| `studio` | AutoMake not found | `export CURIOPUFF_STUDIO=/path/to/AutoMake` |
| `brand:drift` | the Style Bible disagrees with `lib.js` | report it, do not "fix" the bible by guessing |
| `ffprobe` | the gate cannot measure media | install ffmpeg |
| `episodes` | no manifests yet | `python -m pipeline init <id>` |
| `creds:*` | credential file absent | that platform cannot publish yet — expected before setup |
| `ledger` | append-only history is malformed | stop and report; do not truncate it |

## If brand drift is reported

`brand:drift` compares the hex values in `brand/curiopuff_style_bible.md`
against `export const C` in
`AutoMake/curiopuff/templates/base_1080x1920/src/core/lib.js`.

- **Invented colours** — the bible claims a colour the studio does not have.
  This is a contradiction. Show both lists to the operator and ask which is
  authoritative. Never silently edit the bible to match.
- **Missing colours** — canon gained a token. Ask before adding it.

The studio always wins. The bible is a transcription, not a source.

## Never

- Never print the contents of anything in `~/.config/curiopuff/`. Presence only.
- Never "repair" the ledger. It is history.
