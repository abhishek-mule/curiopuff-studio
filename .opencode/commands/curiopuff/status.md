---
description: Overview of every episode, the topic sheet, and the audit ledger
---

Read-only. Zero network calls.

```bash
python -m pipeline status
```

Print the output as-is: state, sheet status, video hash prefix, YouTube video
id, Instagram media id, and any block reason.

Then, per episode the operator asks about:

```bash
python -m pipeline status <episode_id>
python -m pipeline ledger --episode <episode_id>
```

`status <id>` prints the full state history. `ledger` prints the append-only
audit trail — every render, approval, rejection and publish, with the content
hash each one is bound to.

## Interpreting it

- `review_ready` → waiting for the operator's exact phrase.
- `approved` → the phrase is recorded and bound to the current bytes.
- `published` → at least one platform has a receipt.
- `blocked` → the gate refused. The reason is on the manifest; show it.
- A hash prefix that differs from the one in an approval means the approval is
  void. Say that, do not gloss over it.

## Also worth running periodically

```bash
python -m pipeline doctor
```

It checks ffprobe, node, openpyxl, the studio, brand drift against `lib.js`,
credential *presence* (never contents), and ledger integrity.

If `doctor` reports ledger integrity problems, stop and report them — the audit
trail is the record of what was published.
