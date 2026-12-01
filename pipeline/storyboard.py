"""Storyboard lint — read the plan before spending five minutes on a render.

The studio's planner has two modes. A curated topic gets a hand-written plan;
anything else falls back to ``deterministic_scene_plan``, which is a generic
six-scene template: "At first glance it looks simple", "A key mechanism creates
a hidden change", and so on. It is a structurally valid plan and a creatively
empty one.

Rendering that fallback produces a video that passes the technical gate and
fails the brand. So the lint runs *first*, offline, on the plan alone — no
render, no narration, no network. It is deliberately harsh: a preview that says
"looks fine" about template filler is worse than no preview.
"""
from __future__ import annotations

import re
from typing import Any

#: Boilerplate emitted verbatim by ``curiopuff.content.deterministic_scene_plan``.
#: If any of this survives into a script, the plan is the fallback template and
#: the episode has no story of its own.
TEMPLATE_PHRASES = (
    "have you ever wondered",
    "let's break down the real reason",
    "at first glance it looks simple",
    "what you see and what actually happens",
    "a key mechanism creates a hidden change",
    "that change is what drives the visible result",
    "first the condition changes",
    "that is the core reason behind",
    "once you see the mechanism, it makes sense",
    "now you know why",
    "follow for more quick science",
)

#: Openers ``STYLE.md`` explicitly forbids.
BANNED_OPENERS = (
    "did you know",
    "welcome back",
    "today we'll learn",
    "today we will learn",
    "in this video",
    "let's dive in",
    "let's get into it",
)

#: Style Bible §4/§5.
WORDS_TARGET = (80, 120)      # conversational, 25-45 s at ~150 wpm
WORDS_HARD = (50, 140)
SCENE_MIN_SEC = 1.5
SCENE_MAX_SEC = 3.5
MAX_CAPTION_CHUNK_WORDS = 3
MAX_MASCOT_SCENES = 2
TOTAL_SEC = (25.0, 45.0)

REPEAT_RE = re.compile(r"\b(\w+)\s+\1\b", re.IGNORECASE)


def _check(checks: list[dict], ident: str, ok: bool, detail: str,
           *, warn: bool = False) -> None:
    checks.append({"id": ident, "ok": bool(ok), "detail": detail, "warn": warn})


def _scenes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    scenes = plan.get("scenes")
    return [s for s in scenes if isinstance(s, dict)] if isinstance(scenes, list) else []


def _word_count(text: str) -> int:
    return len([w for w in re.split(r"\s+", text.strip()) if w])


def lint(plan: dict[str, Any], script: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a gate-shaped report for a proposed scene plan."""
    checks: list[dict] = []
    scenes = _scenes(plan)

    if not scenes:
        _check(checks, "plan:scenes", False, "the plan contains no scenes")
        return _report(checks, plan)

    narrations = [str(s.get("narration") or "") for s in scenes]
    haystack = " ".join(narrations).lower()

    # 1. Is this the generic template?
    hits = [p for p in TEMPLATE_PHRASES if p in haystack]
    _check(checks, "narration:template", not hits,
           "generic planner boilerplate: " + "; ".join(f'"{h}"' for h in hits)
           if hits else "no template boilerplate")

    # 2. Duplicated adjacent words — the fallback's "why why" bug.
    repeats = sorted({m.group(0).lower() for m in REPEAT_RE.finditer(haystack)})
    _check(checks, "narration:repeat", not repeats,
           "repeated word(s): " + ", ".join(repeats) if repeats
           else "no repeated words")

    # 3. Forbidden openers.
    opened = [b for b in BANNED_OPENERS if b in haystack[:200]]
    _check(checks, "narration:opener", not opened,
           "forbidden opener: " + ", ".join(opened) if opened
           else "opener is not boilerplate")

    # 4. Length.
    words = sum(_word_count(n) for n in narrations)
    hard_ok = WORDS_HARD[0] <= words <= WORDS_HARD[1]
    target_ok = WORDS_TARGET[0] <= words <= WORDS_TARGET[1]
    if not hard_ok:
        _check(checks, "narration:words", False,
               f"{words} words — outside {WORDS_HARD[0]}-{WORDS_HARD[1]}")
    elif not target_ok:
        _check(checks, "narration:words", True,
               f"{words} words — outside the {WORDS_TARGET[0]}-{WORDS_TARGET[1]} target",
               warn=True)
    else:
        _check(checks, "narration:words", True, f"{words} words")

    # 5. Pacing: a new beat every 1.5-3.5 s.
    slow = [(i, float(s.get("duration") or 0)) for i, s in enumerate(scenes, 1)
            if not (SCENE_MIN_SEC <= float(s.get("duration") or 0) <= SCENE_MAX_SEC)]
    _check(checks, "pacing:scenes", not slow,
           "scene(s) outside 1.5-3.5 s: " +
           ", ".join(f"#{i} {d:.1f}s" for i, d in slow) if slow
           else f"{len(scenes)} scenes within 1.5-3.5 s")

    # 6. Total duration.
    total = float(plan.get("total_duration_estimate")
                  or sum(float(s.get("duration") or 0) for s in scenes))
    _check(checks, "pacing:total", TOTAL_SEC[0] <= total <= TOTAL_SEC[1],
           f"{total:.1f}s total" +
           ("" if TOTAL_SEC[0] <= total <= TOTAL_SEC[1]
            else f" — outside {TOTAL_SEC[0]:.0f}-{TOTAL_SEC[1]:.0f}s"))

    # 7. Captions: every scene captioned, 1-3 words per chunk.
    missing = [i for i, s in enumerate(scenes, 1) if not str(s.get("caption") or "").strip()]
    _check(checks, "captions:present", not missing,
           "scene(s) without a caption: " + ", ".join(map(str, missing)) if missing
           else f"{len(scenes)} scene(s) captioned")

    long_chunks: list[str] = []
    for s in scenes:
        for chunk in str(s.get("caption") or "").split("|"):
            if _word_count(chunk) > MAX_CAPTION_CHUNK_WORDS:
                long_chunks.append(chunk.strip())
    _check(checks, "captions:chunks", not long_chunks,
           "caption chunk(s) over 3 words: " + "; ".join(long_chunks[:5]) if long_chunks
           else "all caption chunks are 1-3 words")

    # 8. Mascot discipline: <= 2 appearances.
    mascot = [i for i, s in enumerate(scenes, 1)
              if "mascot" in str(s.get("type") or "").lower()
              or (s.get("visual") or {}).get("mood")]
    _check(checks, "mascot:count", len(mascot) <= MAX_MASCOT_SCENES,
           f"mascot in scene(s) {', '.join(map(str, mascot))} — "
           f"max {MAX_MASCOT_SCENES}" if len(mascot) > MAX_MASCOT_SCENES
           else f"{len(mascot)} mascot scene(s)")

    # 9. At least one Curiosity Reveal.
    reveal = [i for i, s in enumerate(scenes, 1)
              if "reveal" in str(s.get("type") or "").lower() or s.get("reveal")]
    _check(checks, "reveal", bool(reveal),
           "no Curiosity Reveal beat — this is not a CurioPuff video" if not reveal
           else f"reveal at scene(s) {', '.join(map(str, reveal))}")

    # 10. Sources must be compiled into the script.
    if script is not None:
        sources = script.get("sources") or []
        _check(checks, "sources", bool(sources),
               "the compiled script carries no sources — every claim would be "
               "unsourced and the fact gate would block" if not sources
               else f"{len(sources)} source(s) in the script")

    return _report(checks, plan)


def _report(checks: list[dict], plan: dict[str, Any]) -> dict[str, Any]:
    blocking = [c for c in checks if not c["ok"] and not c["warn"]]
    warnings = [c for c in checks if c["warn"]]
    return {
        "ok": not blocking,
        "checks": checks,
        "blocking": blocking,
        "warnings": warnings,
        "planner": plan.get("planner"),
        "scenes": len(_scenes(plan)),
        "total_duration_estimate": plan.get("total_duration_estimate"),
        "total_word_count": plan.get("total_word_count"),
    }


def timeline(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Scene-by-scene cut sheet with start/end times."""
    out: list[dict[str, Any]] = []
    t = 0.0
    for i, scene in enumerate(_scenes(plan), 1):
        dur = float(scene.get("duration") or 0)
        out.append({
            "scene": i,
            "start": round(t, 2),
            "end": round(t + dur, 2),
            "duration": dur,
            "type": scene.get("type"),
            "narration": scene.get("narration"),
            "caption": scene.get("caption"),
            "visual": scene.get("visual"),
        })
        t += dur
    return out
