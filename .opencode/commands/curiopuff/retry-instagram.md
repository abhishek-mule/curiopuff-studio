---
description: Resume an interrupted Instagram publish without creating a second container
---

Episode: `$1` (required).

Use this only after an Instagram publish failed or timed out mid-way. **It must
never re-upload the MP4 while a valid container exists.**

## 1. Look at the existing container

```bash
python -m pipeline status $1
```

The Instagram row shows `container_id`, `state`, and `at`. If no container is
recorded, the previous run failed before Meta accepted the upload — a normal
publish is fine.

## 2. Resume

```bash
python -m pipeline publish $1 --platform instagram
```

The adapter checks the stored `container_id` first:

- `FINISHED` → it publishes that container immediately.
- `IN_PROGRESS` → it polls the existing container.
- `ERROR` / `EXPIRED` → it refuses and preserves state, so the operator can
  decide. Only then, with explicit approval, use `--fresh-ig-container`.

Do **not** reach for `--fresh-ig-container` as a first move. It exists for the
case where Meta itself invalidated the container, not for impatience.

## 3. If it still fails

- Print the exact Meta error and the container id.
- Confirm the approval is still valid (same video hash, same metadata hash).
- Stop. Preserve the container. Recommend the next action.
- Never loop the retry automatically — each attempt is a network side effect
  and belongs in the ledger.
