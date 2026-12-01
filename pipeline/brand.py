"""Brand drift detection.

The v1.x Style Bible invented a palette. That is the kind of mistake that
costs a whole render, so it gets a test rather than a promise: this module
reads the studio's real palette out of `lib.js` and compares it with the hex
values in `brand/curiopuff_style_bible.md`.

Drift is reported, never auto-fixed. Changing the bible is an operator act.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .core import BRAND_DIR, PipelineError

LIB_JS = Path("curiopuff/templates/base_1080x1920/src/core/lib.js")
STYLE_MD = Path("prompt-dump/skills/faceless-shorts-skill/faceless-shorts/styles/curiopuff/STYLE.md")
BIBLE = BRAND_DIR / "curiopuff_style_bible.md"

HEX_RE = re.compile(r"#[0-9A-Fa-f]{6}")
TOKEN_RE = re.compile(r"(\w+)\s*:\s*['\"](#[0-9A-Fa-f]{6})['\"]")

#: Tokens every render depends on. If one disappears, the studio changed shape.
CORE_TOKENS = ("deepPurple", "brightPurple", "bg", "white", "ink", "lime")


def canon_palette(root: Path) -> dict[str, str]:
    """Read ``export const C = {...}`` from the studio's lib.js."""
    path = root / LIB_JS
    if not path.exists():
        raise PipelineError(
            f"Studio palette not found at {path}.",
            hint="Point --studio-root (or CURIOPUFF_STUDIO) at the AutoMake repo.",
        )
    text = path.read_text(encoding="utf-8")
    match = re.search(r"export\s+const\s+C\s*=\s*\{(.*?)\}", text, re.DOTALL)
    if not match:
        raise PipelineError(f"Could not find `export const C = {{...}}` in {path}.")
    palette = {name: hexval.upper() for name, hexval in TOKEN_RE.findall(match.group(1))}
    missing = [t for t in CORE_TOKENS if t not in palette]
    if missing:
        raise PipelineError(
            f"{path} is missing core palette tokens: {', '.join(missing)}.",
        )
    return palette


def bible_hexes(path: Path | None = None) -> set[str]:
    p = path or BIBLE
    if not p.exists():
        raise PipelineError(f"Style Bible not found at {p}.")
    return {h.upper() for h in HEX_RE.findall(p.read_text(encoding="utf-8"))}


def verify(root: Path, *, bible: Path | None = None) -> dict[str, Any]:
    """Compare canon to the bible. Both directions matter."""
    palette = canon_palette(root)
    canon_hexes = {v.upper() for v in palette.values()}
    written = bible_hexes(bible)

    missing = sorted(canon_hexes - written)   # canon has it, bible does not
    invented = sorted(written - canon_hexes)  # bible has it, canon does not

    style_md = root / STYLE_MD
    style_agrees = True
    if style_md.exists():
        style_text = style_md.read_text(encoding="utf-8").upper()
        style_agrees = all(h in style_text for h in
                           (palette[t].upper() for t in ("deepPurple", "lime", "bg")))

    return {
        "ok": not invented and style_agrees,
        "canon_tokens": len(palette),
        "canon_hexes": len(canon_hexes),
        "bible_hexes": len(written),
        "missing_from_bible": missing,
        "invented_in_bible": invented,
        "style_md_agrees": style_agrees,
        "palette": palette,
    }


def summary(report: dict[str, Any]) -> str:
    if report["ok"] and not report["missing_from_bible"]:
        return f"bible matches canon ({report['canon_hexes']} colours)"
    parts = []
    if report["invented_in_bible"]:
        parts.append("invented: " + ", ".join(report["invented_in_bible"]))
    if report["missing_from_bible"]:
        parts.append("missing: " + ", ".join(report["missing_from_bible"]))
    if not report["style_md_agrees"]:
        parts.append("STYLE.md disagrees with lib.js")
    return "; ".join(parts)
