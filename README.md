# CurioPuff Studio

OpenCode-orchestrated episode production: **OpenCode prepares and coordinates,
Arena AI creates, your local machine validates and publishes, and you approve
before anything goes live.**

```text
topics.xlsx → /curiopuff/produce-next → brief → Arena render → Drive download
    → local dry-run → YOUR REVIEW → exact approval phrase → publish.py
    → YouTube private + Instagram Reel → audit log + sheet status
```

## Layout

| Path | Role |
| --- | --- |
| `.opencode/AGENTS.md` | Orchestrator rules (non-negotiable safety contract) |
| `.opencode/commands/curiopuff/` | `produce-next`, `validate`, `publish`, `status`, `retry-instagram` |
| `brand/curiopuff_style_bible.md` | Versioned creative rules sent to Arena by path |
| `brand/assets/` | Mascot PNG + expression references |
| `topics/topics.xlsx` | Topic intake (`topics/schema.md` documents it) |
| `episodes/<id>/` | `brief.md`, `state.json` (resume point), `arena_handoff.md` |
| `uploader/publish.py` | Validation, approval gate, upload, audit log |
| `~/.config/curiopuff/` | Credentials (0600, never in git, never sent to Arena) |

## Setup

```bash
python3 scripts/init_topics.py                      # creates topics/topics.xlsx (idempotent)
python3 -m pip install -r uploader/requirements.txt # only needed for real publishes
```

Credentials (real publish only):

```text
~/.config/curiopuff/youtube_client_secret.json   # OAuth client, 0600
~/.config/curiopuff/youtube_token.json           # created on first OAuth flow, 0600
~/.config/curiopuff/meta.env                     # IG_USER_ID=... / META_ACCESS_TOKEN=..., 0600
```

The 11-expression mascot set is already in `brand/assets/mascot/` (see
`brand/assets/README.md` for the usage table).

## Daily loop

The handoff travels over a **private GitHub repo**, not manual paste:

```bash
opencode run "/curiopuff/produce-next"            # brief + handoff + commit, then STOPS
# tell Arena to read episodes/<id>/arena_handoff.md via its GitHub connector;
# Arena renders, uploads to Drive, writes back arena_result.json

opencode run "/curiopuff/check-arena ep03_phantom_vibration"  # verify + download + dry-run
opencode run "/curiopuff/publish ep03_phantom_vibration"       # only after the exact phrase
opencode run "/curiopuff/status"                              # anywhere in the loop
opencode run "/curiopuff/retry-instagram ep03_phantom_vibration"
```

```text
produce-next → GitHub commit → Arena renders → arena_result.json → GitHub
             → check-arena (pull, verify hashes, download from Drive, dry-run)
             → YOUR REVIEW → approval phrase → publish
```

**GitHub carries** text (briefs, handoffs, `state.json`, `arena_result.json`,
style rules). **Drive carries** binaries (MP4, cover JPG, voiceover).

The run stops here, having made **zero** external publishes:

```text
RESULT: PASSED — ready for review
Please review:
~/CurioPuff/renders/ep03_phantom_vibration.mp4
~/CurioPuff/renders/ep03_phantom_vibration_cover.jpg
Reply with:
APPROVE YOUTUBE PRIVATE | APPROVE INSTAGRAM | APPROVE BOTH | REJECT | REVISE
```

### GitHub access model

| System | GitHub access | Purpose |
|---|---|---|
| OpenCode | Read/write `episodes/`, `topics/`, `brand/` | Briefs, state, read Arena result |
| Arena | Read/write `episodes/` only | Read handoff, write render result |
| You | Full control | Review diffs, approve merges, manage secrets |

- Private repository. Fine-grained PAT scoped to **one repo**, `Contents: Read and write` only — or use GitHub's MCP server OAuth (configured in `opencode.jsonc`).
- No org-wide access, no admin, no workflow permissions, no access to secrets.
- Token in `~/.config/curiopuff/github.env` (gitignored) — never committed, never pasted into Arena, never in `arena_handoff.md`.
- Arena's `render_complete` means the render finished. **It never means approved** — only your exact phrase does that.

## Safety properties (enforced in `publish.py`, not just by prompt)

- `--dry-run` makes **zero** network calls and never needs an approval phrase.
- Publishing requires an exact approval phrase; `yes`/`ok` are refused (exit 2).
- The phrase must authorize the requested destination
  (`APPROVE INSTAGRAM` cannot publish to YouTube).
- A real publish needs a typed `PUBLISH` confirmation (or `--confirm PUBLISH`
  when non-interactive).
- YouTube is always uploaded `private`; public needs separate approval.
- Duplicate publishes are refused unless `--force` **and** `--force-reason`
  are both given; both are recorded in the audit log.
- Instagram container state is preserved: retries query the existing container
  and never re-upload the MP4 (`--fresh-ig-container` is the explicit override).
- Validation catches wrong resolution/codec, out-of-window duration,
  out-of-range `thumbOffsetMs`, empty metadata, hashtag problems, and any
  sidecar source not present in the topic sheet.
- Approval is bound to the artifact SHA-256; changed files void it.
- `published_log.json`, credentials, and renders are gitignored.

## First live run

Episode 2 or 3 only, YouTube **private** only. Instagram unlocks after the
YouTube-private result is reviewed. Making the video public is a separate,
later approval.
