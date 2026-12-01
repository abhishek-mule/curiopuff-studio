# Episode brief — ep03_phantom_vibration

Source row: `topics/topics.xlsx` → `ep03_phantom_vibration` (priority 1, status `pending`).
Operator note: *First real OpenCode production test. YouTube private only. Do not
claim a worldwide prevalence. Use cautious wording: "some people" and "in one study".*

## Episode ID

ep03_phantom_vibration

## Topic

Why your phone can seem to vibrate when it did not.

## Working title

Why Your Phone 'Vibrates' When Nothing Happened

## Target duration

30–60 seconds (no operator override).

## Audience

General mobile short-form viewers, curious non-experts. Nearly everyone owns a
phone, so the hook is universally relatable. No psychology background assumed.

## Core message

Some people feel their phone vibrate when it did not. In one study of 383
medical students in South India, 44.9% reported phantom vibration *or* ringing.
That is an association in one sample — not a proven mechanism and not a
population rate.

## Key points

1. Some people experience phantom vibration or ringing sensations from their
   phone.
2. A study of 383 medical students in South India found 44.9% reported
   phantom vibration *or* ringing.
3. That finding describes **that specific student sample** and does not prove
   the same rate applies to everyone.
4. Higher smartphone use was associated with phantom sensations in that study.

## Required sources and citations

- https://pubmed.ncbi.nlm.nih.gov/36445195/

Every factual claim in the narration must map to this source. If a claim
cannot be supported, cut the claim — do not rephrase it into something
unverifiable.

### Mandatory framing (operator-mandated caveat)

The video MUST end with a careful qualifier, equivalent to:

> "This does not mean half of all people experience it — it means, in one
> study of 383 medical students in South India, 44.9% reported phantom
> vibration or ringing sensations."

Required precision on the numbers:

- **44.9%** = phantom vibration **or** ringing (either) in that sample.
- **27.9%** = phantom vibration alone.
- **21.2%** = ringing alone.
- Never say "44.9% of people" or "half of everyone". Always attach
  "in one study of 383 medical students in South India".

### Other prevalence figures

No number may be borrowed from a different study and attributed to
`PMID 36445195`. If a script ever needs another figure, it must carry its own
source on the manifest and in the description:

| Figure | Study | May be attributed to 36445195? |
| --- | --- | --- |
| 44.9% PVS/PRS · 27.9% PV · 21.2% PRS | 383 medical students, Puducherry, India (`PMID 36445195`) | yes |
| ~89% of undergraduates | Drouin et al. (2012) | **no** — cite Drouin |
| ~68% of medical staff | Rothberg et al. (2010, BMJ) | **no** — cite Rothberg |

The current brief uses only the 36445195 figures. Do not add the others without
adding their sources to `topics/topics.xlsx` and the manifest first.

## Narration style

Per `brand/curiopuff_style_bible.md` §4: second person, present tense, ~150
wpm, one idea per sentence, no filler, no hype words. Preferred phrasing:
"some people", "in one study", "your brain". Banned: "mind-blowing",
"everyone experiences this", "half of all people".

## Visual style rules

Per `brand/curiopuff_style_bible.md` §1–§5 (transcribed from the studio's own
`lib.js` and `STYLE.md`):

- 1080×1920, 30 fps, 25–45 s.
- Palette **only** from canon: Deep Purple `#241044`, Bright Purple `#7C4DFF`,
  Soft White `#F8F7FC`, Pure White `#FFFFFF`, Ink `#211A2E`, Curiosity Lime
  `#D5FF55` (lime only for the surprising fact / reveal insight / antenna
  spark — never decoration).
- Typography: **Inter Black**, one family, oversized, kinetic.
- Keep key action above `y = 1250`; lower-third captions sit near `y = 1430`.
- A new visual beat every 1.5–3.5 s. Never a static hold.
- Include **at least one Curiosity Reveal** (setup → purple wipe → white
  answer → lime flash).

The brain-prediction loop is a **visual metaphor**: a pocket, a fabric brush,
a muscle twitch, a prediction circle that fires early. It may be drawn, but the
narration must not assert it as a proven mechanism.

## Mascot guidance

Per `brand/curiopuff_style_bible.md` §2 and §7: the mascot is a **signature
stamp, not a narrator** — at most **two** brief appearances, ~5% of runtime.
Rendering CurioPuff into every scene is the studio's #1 QA pitfall.

For this episode:

| Beat | Mascot | Notes |
| --- | --- | --- |
| Hook (0–3 s) | one brief `curious` peek | Pat a pocket; phone stays silent. ≤1.5 s on screen. |
| Core (15–45 s) | **none** | The 44.9% number card and the metaphor carry the beat. |
| Outro (last 2–3 s) | one `aha`/`peek` sign-off | Lands with the caveat line. |

Still expressions for the **cover only** come from `brand/assets/mascot/`
(`02_curious.png`, `04_shocked.png`); they are not animation frames and must
not be composited into every scene.

## Required on-screen text

- Hook: `Why does your phone buzz when it didn't?`
- Number card: `44.9%` paired with `in one study of 383 medical students`
- Sample qualifier (must appear with or immediately after the number):
  `medical students in South India`
- Closing caveat line: `One study. One group of students. Not everyone.`
- Citation: `[PubMed 36445195]`

## Cover-frame guidance

Mascot face mid-reaction (surprise/curiosity), one hand on a pocket or holding
a phone, hook text visible and legible at 120px wide. Cover must not display
`44.9%` without the study qualifier. Cover-frame guidance per Style Bible §7;
`thumbOffsetMs` lands inside the hook/evidence beat, not the outro.

## YouTube title rules

≤ 70 chars, front-load the hook, no ALL CAPS, no clickbait. See bible §10.
Working title is 44 chars: `Why Your Phone 'Vibrates' When Nothing Happened`.

## YouTube description rules

2–4 sentences restating the finding **with the sample named**, then:

```text
Sources:
https://pubmed.ncbi.nlm.nih.gov/36445195/
```

`#Shorts` only if the final render is genuinely Shorts-shaped (≤60s vertical).
See bible §10.

## Instagram caption rules

Hook sentence first (it truncates), then 2–4 short sentences, blank line, then
hashtags. Max 2 emoji. The sample qualifier must appear before the number.
See bible §10.

## Hashtag rules

5–8 hashtags, never more than 15, mix of topic and niche tags. Suggested
candidates for Arena to choose from: `#psychology` `#brain` `#science`
`#yourbrain` `#phone` `#phantomvibration` `#curiopuff`. See bible §10.

## Forbidden claims

- ❌ "44.9% of people" / "half of all people" / "most humans" — the rate is
  sample-specific.
- ❌ Any worldwide, universal, or population-level prevalence claim.
- ❌ "Your brain creates fake notifications" stated as established mechanism —
  the source supports an association, not a proven mechanism.
- ❌ Medical, legal, or financial advice (e.g. do not suggest phantom
  vibrations indicate a disorder).
- ❌ Fabricated statistics, quotes, DOIs, or studies.
- See bible §9 for the full list.

## Approval requirements

Nothing publishes without an exact approval phrase from the operator:
`APPROVE YOUTUBE PRIVATE`, `APPROVE INSTAGRAM`, `APPROVE BOTH`, `REJECT`,
`REVISE`. First-run policy for this episode: **YouTube private only**;
Instagram unlocks after the YouTube-private result is reviewed. Making the
video public needs separate, later approval. See `.opencode/AGENTS.md`.
