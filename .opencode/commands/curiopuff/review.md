---
description: Show the gate report and the full review package for an episode
---

Read-only. Zero network calls. **Never publishes.**

Episode: `$1` (required — if empty, run `python -m pipeline status` and ask).

## 1. Gate

```bash
python -m pipeline validate $1
```

Every check prints PASS / WARN / FAIL. If anything blocks, stop and report the
failing checks with their exact details — do not show an approval prompt for
an episode that cannot pass the gate.

## 2. Package

```bash
python -m pipeline review $1
```

Print the output in full: state, video path, SHA-256, duration / resolution /
codecs / fps, YouTube title (with char count), description, tags, Instagram
caption and cover, sources, and every fact claim.

## 3. Ask for a decision

End with exactly:

```text
Reply with exactly one of:
  APPROVE YOUTUBE PRIVATE
  APPROVE INSTAGRAM
  APPROVE BOTH
  REJECT
  REVISE

A plain "yes" or "ok" is not an approval.
```

Then stop. Do not run `approve` — that is the operator's next command, and the
phrase must come from them, not from you.

## If the gate blocks

- Print each blocking check id and detail.
- If facts are not accepted, say so and point at
  `python -m pipeline facts $1 --accept`.
- Suggest `REVISE` when the fix is content (numbers, wording, claims).
- Suggest a re-render when the fix is visual or technical.
