---
description: Record the operator's exact approval phrase against the current render
---

Episode: `$1` (required). Phrase: `$2` (required, exact).

**This is the only command that moves an episode to `approved`.** It does not
publish anything. It does not touch the network.

## 1. Validate the phrase

The phrase must be exactly one of:

```text
APPROVE YOUTUBE PRIVATE
APPROVE INSTAGRAM
APPROVE BOTH
REJECT
REVISE
```

- `REJECT` / `REVISE` are **not** approvals. Use
  `python -m pipeline reject $1 --phrase REVISE --reason "..."` for those.
- If the operator wrote "yes", "ok", "approved", or anything else: stop and ask
  for the exact phrase. Do not translate their intent into an approval.

## 2. Check the state

```bash
python -m pipeline status $1
```

The episode must be `review_ready` (or `approved`, to add the second platform).
If it is `validated`, facts have not been accepted — stop and say so. If it is
`blocked` or `failed`, stop and show the reason.

## 3. Record it

```bash
python -m pipeline approve $1 --phrase "APPROVE YOUTUBE PRIVATE" --reviewer "operator"
```

The command re-runs the full gate, then binds the approval to the current
`artifacts.video.sha256` and the current metadata hash. It refuses if:

- the gate does not pass,
- the phrase does not authorise that platform,
- the same platform is already approved for identical bytes,
- the platform is Instagram and no YouTube-private publish exists.

Do not try to work around a refusal. Report it.

## 4. Report

Print the phrase, the hash prefix it is bound to, and the new state. Then:

```text
Next:
  python -m pipeline publish $1 --platform youtube --dry-run
Then a real publish, which asks you to type PUBLISH.
```

## Hard rules

- Never invent, infer, or pre-fill an approval phrase.
- Never approve both platforms on a first run.
- Never run `approve` "to save time" before the operator has seen the review.
- If any artifact changes after approval, the approval is void — say so plainly
  rather than reusing an old approval.
