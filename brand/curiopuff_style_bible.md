# CurioPuff Style Bible

Version: 1.1.0
Owner: CurioPuff Studio
Scope: every episode, every render, every caption. Arena receives this file by
path — never re-type it into prompts.

Bump the version whenever a rule changes, and record the change in
`brand/CHANGELOG.md`.

| Version | Change |
| --- | --- |
| 1.1.0 | §1/§3 now reference the canonical 11-expression set in `brand/assets/mascot/` by filename instead of a single `mascot.png`; added intensity rule (max 1 strong expression per episode) and anti-flip/transparency rules. |
| 1.0.0 | Initial style bible. |

## 1. Brand

- Name: CurioPuff
- Mascot: the CurioPuff puffball. One mascot only. The canonical assets are
  the **11-expression PNG set** in `brand/assets/mascot/` — there is no single
  `mascot.png`; expressions are selected from that directory by filename.
- Personality: warm, curious, lightly playful, never condescending.
- Topic register: science, technology, history, and "how things work" facts
  explained in under 60 seconds.

## 2. Visual identity

- Aspect ratio: 9:16 vertical, 1080x1920. No exceptions.
- Codec: H.264 video, AAC audio, MP4 container.
- Palette (use only these):
  - Background base: `#FFF7E8`
  - Primary accent: `#FF8A3D`
  - Secondary accent: `#2EC4B6`
  - Text: `#1F2430`
  - Highlight: `#FFD166`
- Typography: one sans-serif family only. Large, high-contrast captions.
  Minimum caption size: 48px at 1080 wide.
- No new mascots, logos, fonts, color systems, stickers, or watermarks.
- Safe margins: keep text and mascot face inside 120px from every edge
  (captions may extend to 90px horizontally, never into the bottom 300px
  where platform UI overlays sit).

## 3. Mascot expression rules

Expressions are selected from `brand/assets/mascot/` by filename. The full
inventory and usage table live in `brand/assets/README.md`.

| Beat | Expression file | Intensity |
| --- | --- | --- |
| Hook (first 3s) | `02_curious.png` | gentle |
| Explanation | `11_neutral.png` → `05_thinking.png` | gentle |
| Twist / surprise | `04_shocked.png` | strong (max 1 per episode) |
| Evidence / citation | `11_neutral.png` | none |
| Outro | `10_wink.png` | gentle |

Supporting set: `01_happy`, `03_confused`, `06_laughing`, `07_excited`,
`08_suspicious`, `09_sad` — available per `brand/assets/README.md`.

- Mascot appears in every scene but never covers the caption block.
- Never distort, recolor, mirror-flip, rotate past ±10°, or add accessories.
- At most one strong-intensity expression (`04_shocked`, `06_laughing`,
  `07_excited`) per episode; rotate gentle expressions otherwise.
- Keep PNG transparency intact when compositing over the palette background.

## 4. Pacing and structure (30–60s)

| Segment | Duration | Content |
| --- | --- | --- |
| Hook | 0–3s | One surprising claim or question |
| Setup | 3–15s | Context in one or two sentences |
| Core | 15–45s | The main explanation, 2–4 beats |
| Evidence | 45–55s | Source-backed proof, on-screen citation |
| Outro | last 2–3s | One-line takeaway + CurioPuff sign-off |

- Cut every 2–4 seconds. No static shot longer than 4 seconds.
- Narration pace: ~150 words per minute. Never rush the evidence beat.

## 5. Narration style

- Second person, present tense, conversational.
- One idea per sentence. Short sentences.
- No filler ("so basically", "arguably"), no hedging without cause.
- Numbers spoken clearly with units.
- Never say "mind-blowing", "crazy", "insane", or "you won't believe".

## 6. Citation rules

- Every factual claim maps to a source listed in the topic sheet.
- Prefer peer-reviewed papers, primary sources, and official documentation.
- On-screen citation format: `[Author/Org, Year]` plus a short URL or DOI in
  the description.
- Never fabricate a source, DOI, statistic, or quote.
- If a claim has no source, cut the claim.

## 7. Metadata rules

### YouTube

- Title: ≤ 70 chars, front-load the hook, no ALL CAPS, no clickbait bait.
- Description: 2–4 sentences, then a `Sources:` list with full URLs, then
  optional `#Shorts` only when the video is genuinely Shorts-shaped.
- Tags: 8–15, topic first, brand tag `CurioPuff` last.
- First upload of any episode: **private**.

### Instagram

- Caption: hook sentence first (it truncates), then 2–4 short sentences,
  then a line break, then hashtags.
- Hashtags: 5–8, never more than 15. Mix of topic and niche tags.
- No emoji walls. Max 2 emoji in the caption.

## 8. Cover frame

- Extracted at the `thumbOffsetMs` declared in `publish.json`.
- Must show the mascot's face and the on-screen hook text.
- Must be legible at 120px wide thumbnail size.
- No platform logos, no subscribe buttons, no borders.

## 9. Forbidden content

- Medical, legal, or financial advice.
- Unverified breaking-news claims.
- Competitor logos or third-party footage without license.
- Political endorsements.
- Any claim that the supplied sources do not support.
