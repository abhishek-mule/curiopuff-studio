"""Hermetic test environment.

The pipeline resolves every root through an environment variable, so the
whole suite runs inside ``tmp_path`` and never touches the real episodes,
topic sheet, or ledger.

This conftest sets those variables *before* importing any pipeline module,
because modules import the path constants at import time.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

# --------------------------------------------------------------------------
# Sandbox roots — must be set before `import pipeline`
# --------------------------------------------------------------------------

SANDBOX = Path(os.environ.setdefault("PYTEST_SANDBOX", "/tmp/curiopuff-tests"))
if SANDBOX.exists():
    shutil.rmtree(SANDBOX, ignore_errors=True)
(SANDBOX / "episodes").mkdir(parents=True)
(SANDBOX / "topics").mkdir(parents=True)
(SANDBOX / "brand").mkdir(parents=True)
(SANDBOX / "state").mkdir(parents=True)

os.environ["CURIOPUFF_EPISODES_DIR"] = str(SANDBOX / "episodes")
os.environ["CURIOPUFF_TOPICS_XLSX"] = str(SANDBOX / "topics" / "topics.xlsx")
os.environ["CURIOPUFF_STATE_DIR"] = str(SANDBOX / "state")
os.environ["CURIOPUFF_BRAND_DIR"] = str(SANDBOX / "brand")
os.environ["CURIOPUFF_CRED_DIR"] = str(SANDBOX / "creds")
os.environ["CURIOPUFF_STUDIO"] = str(SANDBOX / "studio")

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# The sandbox brand dir holds the *real* policies, so tests exercise the
# shipped rules rather than a stub that could drift from them.
for policy in ("voice_policy.json",):
    src = REPO_ROOT / "brand" / policy
    if src.exists():
        shutil.copy(src, SANDBOX / "brand" / policy)

from pipeline import core, manifest as mf, sheet, states  # noqa: E402


# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------

EPISODE_ID = "zz_test_episode"
E2E_ID = "zz_e2e_episode"
SOURCE = "https://pubmed.ncbi.nlm.nih.gov/36445195/"


@pytest.fixture(scope="session")
def sandbox() -> Path:
    return SANDBOX


@pytest.fixture(scope="session")
def topic_sheet() -> Path:
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(sheet.REQUIRED_COLUMNS))
    ws.append([
        EPISODE_ID,
        "Why a test phone seems to vibrate",
        "Why Your Test Phone 'Vibrates'",
        "Some people report it\nIt was measured in one small study",
        SOURCE,
        "pending",
        1,
        "",
    ])
    ws.append([
        E2E_ID,
        "Why a second test phone seems to vibrate",
        "Why Your Second Test Phone 'Vibrates'",
        "Some people report it",
        SOURCE,
        "pending",
        2,
        "",
    ])
    wb.save(core.TOPICS_XLSX)
    return core.TOPICS_XLSX


def make_video(path: Path, *, seconds: float = 6.0,
               size: str = "1080x1920", with_audio: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc=size={size}:rate=30:duration={seconds}",
    ]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                "-c:a", "aac", "-shortest"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", str(path)]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


@pytest.fixture
def studio_project(tmp_path: Path) -> Path:
    """A fake studio project directory with every artifact the adapter expects."""
    root = tmp_path / "studio"
    (root / "curiopuff").mkdir(parents=True, exist_ok=True)
    (root / "curiopuff" / "pipeline.py").write_text("# fake studio\n")

    project = root / "projects" / "test-episode"
    project.mkdir(parents=True, exist_ok=True)
    make_video(project / "final_1080x1920.mp4")

    (project / "qc_report.json").write_text(json.dumps({
        "status": "PASS",
        "issues": [],
        "warnings": ["fact_review requires human review before publish"],
        "duration_seconds": 6.0,
    }))
    (project / "metadata.json").write_text(json.dumps({
        "schemaVersion": "curiopuff.sidecar/1",
        "youtube": {
            "title": "Why Your Test Phone 'Vibrates'",
            "description": "Some people feel a phantom buzz. In one study, 44.9% "
                           "of 383 medical students in South India reported it.",
            "tags": ["psychology", "phone", "curiopuff"],
        },
        "instagram": {
            "caption": "One study. 44.9% of 383 students. Not everyone.",
            "thumbOffsetMs": 1500,
        },
    }))
    (project / "fact_review.json").write_text(json.dumps({
        "claims": [{
            "scene": 1,
            "claim": "44.9% of 383 medical students in South India reported "
                     "phantom vibration or ringing",
            "caption": "44.9%",
            "risk": "medium",
            "source_needed": True,
            "flags": [],
            "review_status": "needs_review",
        }],
    }))
    (project / "script.json").write_text(json.dumps({"sources": [SOURCE]}))
    (project / "data").mkdir(parents=True, exist_ok=True)
    (project / "data" / "voice_generation_log.json").write_text(json.dumps({
        "engine": "kokoro",
        "model": "kokoro-v1.0.onnx",
        "voice": "am_michael",
        "speed": 1.05,
        "license": "apache-2.0",
        "duration": 6.0,
    }))
    (project / "pipeline_report.json").write_text(json.dumps({
        "final_status": "REVIEW_READY",
        "stages": {"scene_plan": {"status": "PASS",
                                  "message": "Scene plan ready (deterministic_test_v1)"}},
    }))
    return root


@pytest.fixture
def episode(studio_project: Path, topic_sheet: Path) -> dict:
    """A fresh, initialised episode pointing at the fake studio project."""
    doc = mf.new(
        EPISODE_ID,
        topic="Why a test phone seems to vibrate",
        working_title="Why Your Test Phone 'Vibrates'",
        sources=[SOURCE],
        key_points=["some people report it"],
    )
    doc["studio"]["project"] = "projects/test-episode"
    doc["studio"]["root"] = str(studio_project)
    (core.EPISODES_DIR / EPISODE_ID).mkdir(parents=True, exist_ok=True)
    brief = core.EPISODES_DIR / EPISODE_ID / "brief.md"
    brief.write_text("# Episode brief\n\nFully specified by the operator.\n")
    mf.save(doc)
    return doc


@pytest.fixture
def ledger_path(tmp_path: Path) -> Path:
    return tmp_path / "ledger.jsonl"
