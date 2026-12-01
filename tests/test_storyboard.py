"""Storyboard lint — catch a generic plan before it costs a render."""
from __future__ import annotations

import copy

from pipeline import storyboard

#: Mirrors ``curiopuff.content.deterministic_scene_plan`` for a topic it has no
#: hand-written plan for. The exact strings matter: they are what the lint
#: keys on.
FALLBACK = {
    "topic": "Why your phone can seem to vibrate when it did not",
    "planner": "deterministic",
    "total_duration_estimate": 33.0,
    "total_word_count": 92,
    "scenes": [
        {"type": "hook_question", "duration": 5.0,
         "narration": "Have you ever wondered why why your phone can seem? "
                      "Let's break down the real reason in simple steps.",
         "caption": "WHY YOUR PHONE CAN SEEM  | WHY?",
         "visual": {"headline": "WHY YOUR PHONE CAN SEEM TO"}},
        {"type": "comparison", "duration": 5.5,
         "narration": "At first glance it looks simple. But what you see and "
                      "what actually happens are different.",
         "caption": "LOOKS SIMPLE | HIDDEN CHANGE", "visual": {}},
        {"type": "hidden_mechanism", "duration": 6.0,
         "narration": "A key mechanism creates a hidden change. That change is "
                      "what drives the visible result.",
         "caption": "KEY MECHANISM | HIDDEN CHANGE", "visual": {}},
        {"type": "process_steps", "duration": 6.0,
         "narration": "First the condition changes, then the effect builds, and "
                      "finally you see the result.",
         "caption": "CHANGE | EFFECT | RESULT", "visual": {}},
        {"type": "reveal_payoff", "duration": 6.0,
         "narration": "That is the core reason behind why your phone can seem. "
                      "Once you see the mechanism, it makes sense.",
         "caption": "CORE REASON | MAKES SENSE", "visual": {}},
        {"type": "mascot_wrap", "duration": 4.5,
         "narration": "Now you know why. Follow for more quick science.",
         "caption": "NOW YOU KNOW | QUICK SCIENCE",
         "visual": {"mood": "curious"}},
    ],
}

GOOD = {
    "topic": "Why your phone can seem to vibrate when it did not",
    "planner": "hand",
    "total_duration_estimate": 28.0,
    "total_word_count": 78,
    "scenes": [
        {"type": "hook_question", "duration": 3.5,
         "narration": "Your phone buzzes in your pocket. You check. Nothing there.",
         "caption": "POCKET BUZZ | DARK SCREEN"},
        {"type": "metaphor", "duration": 3.5,
         "narration": "It happens again an hour later. Still nothing.",
         "caption": "AGAIN | NOTHING"},
        {"type": "claim", "duration": 3.5,
         "narration": "This is not a broken phone. It is a prediction.",
         "caption": "NOT BROKEN | A PREDICTION"},
        {"type": "mechanism", "duration": 3.5,
         "narration": "Your brain learns the buzz pattern from hundreds of notifications.",
         "caption": "BRAIN LEARNS | THE PATTERN"},
        {"type": "mechanism", "duration": 3.5,
         "narration": "So it fills the gap when the signal is ambiguous.",
         "caption": "FILLS THE GAP"},
        {"type": "reveal_payoff", "duration": 3.5,
         "narration": "A fabric brush against your leg can feel like a buzz.",
         "caption": "FABRIC BRUSH | A BUZZ"},
        {"type": "evidence", "duration": 3.5,
         "narration": "In one study, 44.9 percent of 383 medical students reported it.",
         "caption": "44.9% | ONE STUDY"},
        {"type": "caveat", "duration": 3.5,
         "narration": "That is one group. Not everyone. But it is real.",
         "caption": "ONE GROUP | NOT EVERYONE"},
    ],
}

SOURCES = {"sources": ["https://pubmed.ncbi.nlm.nih.gov/36445195/"]}


def ids(report: dict) -> set[str]:
    return {c["id"] for c in report["blocking"]}


def test_the_fallback_template_is_rejected():
    report = storyboard.lint(FALLBACK, {"sources": []})
    assert not report["ok"]
    assert {"narration:template", "narration:repeat", "pacing:scenes",
            "sources"} <= ids(report)


def test_a_topic_specific_plan_passes():
    report = storyboard.lint(GOOD, SOURCES)
    assert report["ok"], [c["detail"] for c in report["blocking"]]


def test_missing_sources_blocks():
    report = storyboard.lint(GOOD, {"sources": []})
    assert "sources" in ids(report)


def test_too_many_mascot_scenes_blocks():
    plan = copy.deepcopy(GOOD)
    for scene in plan["scenes"][:3]:
        scene["type"] = "mascot_" + scene["type"]
    report = storyboard.lint(plan, SOURCES)
    assert "mascot:count" in ids(report)


def test_a_caption_chunk_over_three_words_blocks():
    plan = copy.deepcopy(GOOD)
    plan["scenes"][0]["caption"] = "YOUR PHONE BUZZES IN YOUR POCKET | CHECK"
    assert "captions:chunks" in ids(storyboard.lint(plan, SOURCES))


def test_no_reveal_blocks():
    plan = copy.deepcopy(GOOD)
    for scene in plan["scenes"]:
        scene["type"] = scene["type"].replace("reveal_payoff", "evidence")
    assert "reveal" in ids(storyboard.lint(plan, SOURCES))


def test_a_banned_opener_blocks():
    plan = copy.deepcopy(GOOD)
    plan["scenes"][0]["narration"] = "Did you know your phone can buzz for no reason?"
    assert "narration:opener" in ids(storyboard.lint(plan, SOURCES))


def test_too_short_blocks():
    plan = copy.deepcopy(GOOD)
    plan["scenes"] = plan["scenes"][:2]
    plan["total_duration_estimate"] = 7.0
    report = storyboard.lint(plan, SOURCES)
    assert {"narration:words", "pacing:total"} <= ids(report)


def test_timeline_is_cumulative():
    cuts = storyboard.timeline(GOOD)
    assert cuts[0]["start"] == 0.0
    assert cuts[1]["start"] == cuts[0]["end"]
    assert cuts[-1]["end"] == 28.0


def test_empty_plan_is_rejected():
    assert not storyboard.lint({"scenes": []})["ok"]
