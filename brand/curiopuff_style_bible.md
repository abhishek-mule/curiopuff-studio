# CurioPuff Style Bible

**Version:** 2.0.0
**Status:** corrected. Supersedes v1.x, which contained invented values.
**Owner:** the operator. Changes require explicit approval.

---

## 0. Provenance and precedence

Every value in this file is transcribed from the studio's own canon. Nothing
here is invented, estimated, or "close enough".

| Source of truth | Path (in the `AutoMake` studio repo) |
| --- | --- |
| Render palette (code) | `curiopuff/templates/base_1080x1920/src/core/lib.js` → `export const C` |
| Style canon (prose) | `prompt-dump/skills/faceless-shorts-skill/faceless-shorts/styles/curiopuff/STYLE.md` |
| Brand system | `docs/curiopuff_brand_system.md` |
| Component zoo | `curiopuff/templates/base_1080x1920/src/core/kit.js` |
| Mascot stills | `assets/mascot/*.png` (11 expressions) |

**Precedence:** if this file ever disagrees with `lib.js` or `STYLE.md`, the
studio wins and this file is a bug. `python -m pipeline doctor` checks for
drift and fails loudly.

> **Lesson learned (v1.x):** a previous version of this file declared a warm
> cream-and-orange palette that existed nowhere in the studio, plus a
> mascot-in-every-scene rule. A render built to that spec would have been
> off-brand and would have tripped the studio's own #1 QA pitfall. Never write
> a brand value here that you did not read out of canon.

---

## 1. Palette (strict)

Values are the exact tokens exported by `lib.js`. The `C.*` name is what the
renderer actually uses.

| Role | Name | Hex | Token | Usage rule |
| --- | --- | --- | --- | --- |
| Primary | Deep Purple | `#241044` | `C.deepPurple` | Dark storytelling scenes, Curiosity Reveal circles, anchor cards |
| Secondary | Bright Purple | `#7C4DFF` | `C.brightPurple` | Animated shapes, reveal-wipe halos, metaphor accents |
| Background | Soft White | `#F8F7FC` | `C.bg` | Light scenes, generous negative space |
| Text on dark | Pure White | `#FFFFFF` | `C.white` | Kinetic type, the answer inside a reveal |
| Text on light | Ink | `#211A2E` | `C.ink` | Bold type on `#F8F7FC`, outlines |
| Highlight | Curiosity Lime | `#D5FF55` | `C.lime` | **Only** surprising facts, reveal insights, the antenna spark |
| Emphasis tint | Purple Tint | `#B69CFF` | `C.purpleTint` | `*word` caption emphasis in normal pacing |
| Deep shadow | Purple Deep | `#180930` | `C.purpleDeep` | Depth behind dark scenes |
| Mid purple | Purple Mid | `#371B66` | `C.purpleMid` | Secondary dark surfaces |
| Soft purple | Purple Soft | `#EBE6F8` | `C.purpleSoft` | Quiet panels on light scenes |
| Lime soft | Lime Soft | `#ECFFB0` | `C.limeSoft` | Antenna glow falloff only |
| Mascot body | Puff Body | `#FAF7EE` | `C.puffBody` | CurioPuff fill |
| Mascot shade | Puff Shade | `#E2DCEB` | `C.puffShade` | CurioPuff underside |

**Lime discipline.** `#D5FF55` is a signal, not decoration. It marks the one
surprising fact or the Curiosity Reveal insight. A video where lime appears in
more than a couple of moments has already failed QA.

---

## 2. Composition rule: 80 / 15 / 5

| Slice | Share | Content |
| --- | --- | --- |
| Purple/White storytelling | **80%** | Kinetic **Inter Black** type, alternating `#241044` and `#F8F7FC` scenes, clean negative space, smooth ease-out/overshoot |
| Visual metaphor | **15%** | One minimal geometric object per idea (`K.hourglass`, `K.memoryStack`, `K.brainLens`, `K.ratioBar`, `K.questionOrb`) |
| Mascot moments | **5%** | At most **two** brief CurioPuff appearances — a hook peek or a closing aha |

The mascot is a signature stamp, not a narrator. It never carries the story
and never appears in every scene.

---

## 3. Signature effect: the Curiosity Reveal

Every episode contains **at least one** four-step Curiosity Reveal
(`K.curiosityReveal(...)`):

1. **Setup** — a question or an odd object on a clean frame.
2. **Purple reveal** — an expanding Deep/Bright Purple circle or shape reframes it.
3. **White answer** — the answer lands in bold Pure White type.
4. **Lime flash** — `#D5FF55` fires **only** on the final surprising insight.

This beat is the channel's fingerprint. If an episode has no reveal, it is not
a CurioPuff episode.

---

## 4. Storytelling and pacing

- **Curiosity in the first ~1.5 s.** Open on a paradox, tension, or an
  impossible stake. Never open with "Did you know", "Welcome back", or "Today
  we'll learn".
- **A new visual beat every 1.5–3.5 s.** A shift, a metaphor, or a reveal —
  never a static hold.
- **One idea per sentence.** Second person, present tense, roughly 150 wpm.
- **The story stands without the mascot.** Type and metaphor carry it.
- **Length: 25–45 s**, 1080×1920, 30 fps.

---

## 5. Typography and safe zones

- **Family:** Inter Black (`fonts/Inter-Black.otf`). One family. The weight
  carries the hierarchy.
- **Frame:** 1080×1920 at 30 fps.
- **Keep key action above `y = 1250`.** Lower-third captions live around
  `y = 1430` and need clean space.
- **Never crowd the frame.** Negative space is a brand asset, not wasted room.

---

## 6. Captions

A `script.json` line looks like:

```json
{ "text": "…", "caps": "MEASURED BY !NOVELTY | NOT !HOURS", "reveal": true }
```

- `|` splits caption chunks — 1–3 words each.
- `*word` → soft Bright Purple tint `#B69CFF` for ordinary emphasis.
- `!word` → Curiosity Lime `#D5FF55`. With `"reveal": true`, `*word` also
  resolves to lime. Both are reserved for a genuine surprise or reveal.

---

## 7. Mascot

**In motion:** the vector component `K.curioPuff({ x, y, s, mood, look,
bounce, sparks, flip })`. Moods are `curious`, `aha`, `peek`. The antenna tip
glows lime; three small lime sparks fire on an insight.

**As stills:** 11 expression PNGs live at `AutoMake/assets/mascot/`
(`01_happy` … `11_neutral`). They are for covers and review frames — not for
animating the mascot through a scene.

**Silhouette:** rounded cloud body in `#FAF7EE` with `#E2DCEB` underside, Ink
`#211A2E` outline, asymmetric curious brows, two large dark oval eyes that
track toward the subject, a curled antenna ending in a lime bulb.

**Casting rule:** at most two appearances per episode, ~5% of runtime.

---

## 8. Audio

- Narration: the operator-approved voice. Voice choice is gated by
  `docs/voice_release_decision.md` — a voice with `approved_for_publish:
  false` cannot ship.
- Loudness target: **−14 LUFS integrated**, true peak **≤ −1.5 dBTP**.
- Music and SFX sit under the voice; never compete with it.

---

## 9. Content integrity

- Every factual claim maps to a source listed on the episode manifest.
- Numbers keep their sample qualifier. "44.9% of people" is banned when the
  study says 44.9% of 383 medical students in South India.
- No invented statistics, quotes, DOIs, or studies. If a claim cannot be
  supported, cut it — do not rephrase it into something unverifiable.
- No medical, legal, or financial advice.

---

## 10. Publishing

Approval is a phrase, bound to bytes, recorded in the episode manifest and the
ledger:

- YouTube uploads as **private**. Public requires a separate, later approval.
- Instagram is locked until a YouTube-private publish has been reviewed.
- Nothing publishes without `APPROVE YOUTUBE PRIVATE`, `APPROVE INSTAGRAM`, or
  `APPROVE BOTH`. `REJECT` and `REVISE` void every existing approval.

See `.opencode/AGENTS.md` for the operating rules.

---

## 11. QA pitfalls

1. **Mascot in every scene.** Hard fail. Two appearances, ~5% total.
2. **Lime used as decoration.** Hard fail. Signal only.
3. **Crowded frames.** Keep action above `y = 1250`.
4. **No Curiosity Reveal.** Not a CurioPuff video.
5. **Wrong palette.** Any hex not in §1 is a bug, not a creative choice.
6. **Unqualified numbers.** A rate without its sample is a factual error.
