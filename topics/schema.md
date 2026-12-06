# Topic sheet schema

Source of truth: `topics/topics.xlsx` (sheet name: `topics`).

One row per episode. Never delete a row — set `status` to `failed` or
`archived` instead.

The sheet is the **intake queue**, not the record of what happened. The record
is `episodes/<episode_id>/episode.json` plus `state/ledger.jsonl`. The pipeline
writes `status` back into this sheet as a convenience; it never reads state from
it.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `episode_id` | text | yes | Stable ID, e.g. `ep03_phantom_vibration`. Primary key. |
| `topic` | text | yes | The subject in one line. |
| `working_title` | text | yes | Provisional YouTube title, ≤ 70 chars. |
| `key_points` | text | yes | 2–4 points, separated by `;` or newlines. |
| `sources` | text | yes | One URL per line, or `;`-separated. Every claim must map to one. |
| `status` | enum | yes | See below. |
| `priority` | int | yes | Lower number = higher priority. `1` is top. |
| `notes` | text | no | Operator notes, revision requests, block reasons. |

## Status values

Written by `python -m pipeline`, never by hand.

| Status | Source of truth |
| --- | --- |
| `pending` | no manifest yet |
| `brief_ready` | manifest `briefed` — brief written, not rendered |
| `rendering` | manifest `rendering` — studio running |
| `render_complete` | manifest `rendered` — artifacts stamped |
| `downloaded` | manifest `validated` — offline gate passed |
| `needs_review` | manifest `review_ready` — waiting for the operator |
| `approved_youtube_private` | manifest `approved` (YouTube only) |
| `approved_instagram` | manifest `approved` (Instagram only) |
| `approved_both` | manifest `approved` (both) |
| `published_youtube_private` | publish receipt for YouTube |
| `published_instagram` | publish receipt for Instagram |
| `published_both` | publish receipts for both |
| `blocked` | manifest `blocked` — see `notes` for the exact check |
| `failed` | manifest `failed` — see `notes` |
| `out_of_band` | manifest arrived from an external render (Arena → Drive); never produced locally |

`out_of_band` is a hard exclusion, not a priority. The manifest also carries
`intake: "out_of_band"`, so editing this sheet cell back to `pending` does not
make the episode producible.

Two legacy values (`sent_to_arena`, `produced`) may still appear on old rows.
They carry no meaning in the current pipeline.

## Selection rule

`/curiopuff/produce-next` picks the lowest `priority` number among rows with
status `pending`. If two rows tie on the top priority, it stops and asks the
operator which one to produce. It never picks a row that is not `pending`
(including `out_of_band`), and it refuses a row whose `topic` or `sources` is
empty — a topic without a source cannot become a sourced episode.

Before selecting, run `python -m pipeline topic-audit`. Exact and high
similarity topic/title pairs are excluded from `topic-next`; resolve the sheet
rows explicitly instead of silently making another episode on the same idea.
`python -m pipeline topic-next` shows the highest-priority unique, complete
candidate and refuses a priority tie.
