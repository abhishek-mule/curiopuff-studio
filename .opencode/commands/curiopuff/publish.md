---
description: Dry-run the payload, then publish after a typed PUBLISH confirmation
---

Episode: `$1` (required). Platform: `$2` — `youtube` or `instagram`
(if omitted on a first run, use `youtube` and say why).

**Never run this without an existing approval.** Check first:

```bash
python -m pipeline status $1
```

The state must be `approved`, and `approved` must list the platform.

## 1. Dry run (always, no exceptions)

```bash
python -m pipeline publish $1 --platform <platform> --dry-run
```

This prints the exact request body and the approval status. Zero network calls.
Show the payload to the operator in full: title, description, tags, privacy,
caption, cover.

If the approval is not valid, stop. If the gate blocks, stop and show the
blocking checks.

## 2. Confirm

Ask the operator to confirm the real upload. Then run:

```bash
python -m pipeline publish $1 --platform <platform>
```

It will prompt for the literal word `PUBLISH`. That prompt is not a formality —
anything else aborts before any network call. (For unattended runs the CLI also
accepts `--confirm PUBLISH`, which is ledgered as a flag confirmation.)

The command refuses when:

- the state is not `approved`,
- the approval is bound to different bytes (re-render or metadata edit),
- a ledger entry already records this exact `{episode, platform, hash}`,
- Instagram is requested before a YouTube-private publish exists.

## 3. Report

YouTube — print the video id, the Studio URL, and:

```text
Privacy: private. Making it public requires a separate, later approval.
```

Instagram — print the media id and the permalink.

Then print `python -m pipeline status $1` so the operator sees the new state.

## Hard rules

- YouTube always uploads **private**. There is no code path to `public` here.
- Never delete, re-upload, or "fix" an existing upload from this command.
- Never use `--force` to work around a duplicate. If it is genuinely needed,
  require `--force-reason` and repeat the reason back to the operator.
- Never create a second Instagram container while a valid one exists.
- On failure: preserve state, show the exact error, recommend the retry
  command. Do not silently retry.
