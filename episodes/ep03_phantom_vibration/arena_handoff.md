> **SUPERSEDED — do not act on this file.** Rendering moved to the local
> AutoMake studio; the Arena-over-GitHub handoff is retired. This file is kept
> for history only. The live workflow is `python -m pipeline` (see
> `.opencode/AGENTS.md`). Nothing reads this document.

---

# Arena Render Handoff — ep03_phantom_vibration

**Channel:** private GitHub repository `curiopuff-studio` (Arena GitHub connector).
**Contract:** read the files below, render, upload large artifacts to Drive,
then write back `arena_result.json` to this same directory.

> This handoff is metadata only. It contains **no credentials, tokens, or
> secrets** — do not ask for any, and do not store any in this repository.

## Read these files

- `/brand/curiopuff_style_bible.md` — authoritative creative + visual rules (v1.1.0)
- `/brand/assets/mascot/` — canonical 11-expression PNG set
- `/brand/assets/README.md` — expression usage table and intensity rules
- `/episodes/ep03_phantom_vibration/brief.md` — topic, sources, constraints
- `/topics/topics.xlsx` — source row `ep03_phantom_vibration`

### Mascot expression casting for this episode

| Beat | File |
| --- | --- |
| Hook (0–3s) | `02_curious.png` |
| Setup (3–15s) | `11_neutral.png` |
| Core (15–45s) | `04_shocked.png` (the single strong expression) → `05_thinking.png` |
| Evidence (45–55s) | `11_neutral.png` |
| Outro (2–3s) | `10_wink.png` |

## Render requirements

- Produce `ep03_phantom_vibration.mp4`
- Produce `ep03_phantom_vibration_cover.jpg`
- Produce `ep03_phantom_vibration.publish.json`
- Use `voice-00` for narration
- Video: 1080x1920, H.264, AAC, MP4, duration **3–60 seconds**
- Upload large artifacts to Google Drive:
  `CurioPuff Studio / 02_Episode_Renders`
- Do **not** publish to YouTube or Instagram
- Do **not** store credentials in this repository

## Non-negotiable content rules (operator-mandated)

1. Mandatory closing caveat, in both narration and on-screen text:

   > "This does not mean half of all people experience it — it means, in one
   > study of 383 medical students in South India, 44.9% reported phantom
   > vibration or ringing sensations."

2. Number precision — 44.9% is phantom vibration **or** ringing;
   27.9% vibration alone; 21.2% ringing alone. Never show `44.9%` without
   naming the sample.
3. Banned phrasings: "44.9% of people", "half of all people", "everyone
   experiences this", "your brain creates fake notifications" (as established
   mechanism), any worldwide prevalence claim.
4. Preferred phrasings: "some people", "in one study", "in that study",
   "your brain".
5. No medical framing — do not imply phantom vibrations indicate a disorder.
6. Keep the bottom 300px clear of text.
7. Required on-screen text: hook question, `44.9%` + `in one study of 383
   medical students`, `[PubMed 36445195]`, closing qualifier line.

## Sidecar contract

`ep03_phantom_vibration.publish.json` must contain: `episode_id`,
`sidecar_version`, `video_file`, `cover_file`, `thumbOffsetMs`,
`youtube.title`, `youtube.description`, `youtube.tags`,
`instagram.caption`, `instagram.hashtags`, `sources`, `content_hash`.

`sources` must be exactly:
`["https://pubmed.ncbi.nlm.nih.gov/36445195/"]`

## Completion contract

When complete, create:

`/episodes/ep03_phantom_vibration/arena_result.json`

Must include:

- `episode_id` = `ep03_phantom_vibration`
- `status` = `render_complete`
- `drive_folder`
- `artifacts[]` with `name`, `drive_file_id`, `sha256`
- `duration_sec`, `resolution`, `video_codec`, `audio_codec`, `thumbOffsetMs`
- `warnings[]`

If **any** artifact is missing or the render is partial, set
`status` = `render_failed` and explain why in `failure_reason`.
Do not set `render_complete` unless all three artifacts exist.

> `render_complete` means the render finished. It does **not** mean approved.
> Publication requires the human operator's exact approval phrase.

## Do not

- Do not publish anywhere.
- Do not commit credentials, tokens, or secrets.
- Do not modify `brief.md`, `topics/`, or `brand/` — read-only for Arena.
- Do not mark the episode `approved` or update `topics.xlsx` status.
