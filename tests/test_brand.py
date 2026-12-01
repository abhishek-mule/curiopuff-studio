"""Brand drift: the bible must not contain a colour the studio does not have."""
from __future__ import annotations

from pathlib import Path

import pytest

from pipeline import brand
from pipeline.core import PipelineError

LIB = """
export const C = {
  deepPurple: '#241044',
  brightPurple: '#7C4DFF',
  bg: '#F8F7FC',
  white: '#FFFFFF',
  ink: '#211A2E',
  lime: '#D5FF55',
};
"""


def _studio(tmp_path: Path, lib: str = LIB) -> Path:
    root = tmp_path / "studio"
    (root / brand.LIB_JS).parent.mkdir(parents=True, exist_ok=True)
    (root / brand.LIB_JS).write_text(lib)
    (root / brand.STYLE_MD).parent.mkdir(parents=True, exist_ok=True)
    (root / brand.STYLE_MD).write_text("#241044 #D5FF55 #F8F7FC")
    return root


def test_parses_the_real_shape_of_lib_js(tmp_path):
    palette = brand.canon_palette(_studio(tmp_path))
    assert palette["deepPurple"] == "#241044"
    assert palette["lime"] == "#D5FF55"


def test_invented_colour_is_caught(tmp_path):
    root = _studio(tmp_path)
    bible = tmp_path / "bible.md"
    bible.write_text("#241044 #7C4DFF #F8F7FC #FFFFFF #211A2E #D5FF55 #FFF7E8")
    report = brand.verify(root, bible=bible)
    assert not report["ok"]
    assert report["invented_in_bible"] == ["#FFF7E8"]


def test_missing_colour_is_reported(tmp_path):
    root = _studio(tmp_path)
    bible = tmp_path / "bible.md"
    bible.write_text("#241044 #FFFFFF")
    report = brand.verify(root, bible=bible)
    assert "#D5FF55" in report["missing_from_bible"]


def test_a_faithful_bible_passes(tmp_path):
    root = _studio(tmp_path)
    bible = tmp_path / "bible.md"
    bible.write_text("#241044 #7C4DFF #F8F7FC #FFFFFF #211A2E #D5FF55")
    assert brand.verify(root, bible=bible)["ok"]


def test_missing_core_token_raises(tmp_path):
    root = _studio(tmp_path, lib="export const C = { deepPurple: '#241044' };")
    with pytest.raises(PipelineError, match="missing core palette"):
        brand.canon_palette(root)


def test_the_real_repo_bible_matches_the_real_studio():
    """Guard against regression: this repo's bible vs the actual studio."""
    from tests.conftest import REPO_ROOT

    studio_root = Path.home() / "Desktop/projects/AutoMake"
    if not (studio_root / brand.LIB_JS).exists():
        pytest.skip("studio not present on this machine")
    report = brand.verify(studio_root,
                          bible=REPO_ROOT / "brand" / "curiopuff_style_bible.md")
    assert not report["invented_in_bible"], report["invented_in_bible"]
    assert report["style_md_agrees"]
