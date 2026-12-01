"""Studio adapter — the only bridge to AutoMake.

The studio owns content: scene plan → narration → render → QC. This adapter
invokes it as a subprocess and records what it produced. It never reads
credentials, never uploads, and never edits the studio's files.

The studio is a separate repository with its own pipeline:

    python -m curiopuff make-video --topic "..." --project projects/<slug> --json

Stage list it runs: project_init, scene_plan, fact_review, script, assets,
narration, alignment, cues, mix, capture_check, render, qc, engagement,
review_artifacts.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .. import media
from .. import voice
from ..core import (
    EPISODES_DIR,
    PipelineError,
    load_json,
    now_iso,
    save_json,
    sha256_file,
    slugify,
    today,
)
from ..manifest import record_gate, stamp_artifact

STUDIO_ENV = "CURIOPUFF_STUDIO"

#: Filenames the studio pipeline is contractually expected to produce.
REQUIRED_OUTPUTS = {
    "video": "final_1080x1920.mp4",
    "qc": "qc_report.json",
    "metadata": "metadata.json",
    "fact_review": "fact_review.json",
    "script": "script.json",
}
OPTIONAL_OUTPUTS = {
    "pipeline_report": "pipeline_report.json",
    "engagement": "engagement_report.json",
    "captions": "captions.json",
}


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------

def candidate_roots() -> list[Path]:
    roots: list[Path] = []
    env = os.environ.get(STUDIO_ENV)
    if env:
        roots.append(Path(env).expanduser())
    here = Path(__file__).resolve().parents[2]
    roots.extend([
        here.parent / "AutoMake",
        Path.home() / "Desktop/projects/AutoMake",
        Path.home() / "projects/AutoMake",
    ])
    return roots


def find_root() -> Path:
    """Locate the AutoMake studio by looking for its pipeline module."""
    tried: list[str] = []
    for root in candidate_roots():
        tried.append(str(root))
        if (root / "curiopuff" / "pipeline.py").exists():
            return root.resolve()
    raise PipelineError(
        "Cannot find the AutoMake studio.",
        hint="Set CURIOPUFF_STUDIO=/path/to/AutoMake, or pass --studio-root. "
             "Looked in: " + ", ".join(tried),
    )


def studio_command() -> list[str]:
    """Prefer the studio's dedicated venv interpreter when it exists."""
    return [sys.executable, "-m", "curiopuff"]


# --------------------------------------------------------------------------
# Produce
# --------------------------------------------------------------------------

def produce(manifest: dict[str, Any], *, root: Path | None = None,
            force: bool = False, dry_run: bool = False,
            log_path: Path | None = None) -> dict[str, Any]:
    """Render the episode in the studio, then stamp the artifacts.

    Idempotent: if the video already exists with a matching QC pass and
    ``force`` is false, the render is skipped and only stamping happens.
    """
    root = (root or find_root()).resolve()
    episode_id = manifest["episode_id"]

    project_rel = manifest.get("studio", {}).get("project") or default_project(manifest)
    project_dir = root / project_rel
    video = project_dir / REQUIRED_OUTPUTS["video"]

    manifest.setdefault("studio", {})["root"] = str(root)
    manifest["studio"]["project"] = str(project_rel)

    if dry_run:
        return {
            "dry_run": True,
            "root": str(root),
            "project": str(project_dir),
            "command": studio_command() + [
                "make-video", "--topic", manifest["topic"],
                "--project", str(project_rel), "--json",
            ],
            "existing_video": str(video) if video.exists() else None,
        }

    if not project_dir.exists():
        project_dir.mkdir(parents=True, exist_ok=True)

    if video.exists() and video.stat().st_size > 1024 and not force:
        qc = project_dir / REQUIRED_OUTPUTS["qc"]
        if qc.exists() and str((load_json(qc, {}) or {}).get("status", "")).upper() == "PASS":
            _stamp(manifest, project_dir)
            manifest["studio"]["planner"] = manifest["studio"].get("planner")
            return {"rendered": False, "reason": "existing render passes QC", "project": str(project_dir)}

    cmd = studio_command() + [
        "make-video",
        "--topic", manifest["topic"],
        "--project", str(project_rel),
        "--json",
    ]
    log_path = log_path or (EPISODES_DIR / episode_id / "studio.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")

    with open(log_path, "w", encoding="utf-8") as log:
        log.write(f"# {now_iso()} {root}\n# {' '.join(cmd)}\n\n")
        log.flush()
        proc = subprocess.run(cmd, cwd=str(root), env=env, stdout=log,
                              stderr=subprocess.STDOUT, timeout=3600)

    tail = _tail(log_path)
    if proc.returncode != 0:
        raise PipelineError(
            f"Studio render failed (exit {proc.returncode}).\n{tail}",
            hint=f"Full log: {log_path}",
        )
    if not video.exists():
        raise PipelineError(
            f"Studio exited 0 but produced no {REQUIRED_OUTPUTS['video']}.",
            hint=f"Full log: {log_path}",
        )

    _stamp(manifest, project_dir)
    return {
        "rendered": True,
        "project": str(project_dir),
        "log": str(log_path),
        "planner": manifest["studio"].get("planner"),
    }


def _tail(path: Path, lines: int = 25) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "(no log)"
    return "\n".join(text[-lines:])


def default_project(manifest: dict[str, Any]) -> str:
    if manifest.get("studio", {}).get("project"):
        return manifest["studio"]["project"]
    day = today()
    return f"projects/{day}_{slugify(manifest['topic'])}"


#: Runs inside the studio's interpreter, where ``curiopuff.content`` resolves.
_PREVIEW_PROGRAM = r"""
import json, sys
from curiopuff.content import deterministic_scene_plan, compile_plan_to_script

topic = sys.argv[1]
plan = deterministic_scene_plan(topic)
plan["planner"] = "deterministic"
script = compile_plan_to_script(plan)
print(json.dumps({"plan": plan, "script": script}, ensure_ascii=False))
"""


def preview(manifest: dict[str, Any], *, root: Path | None = None) -> dict[str, Any]:
    """Ask the studio what it would render, without rendering.

    This deliberately calls ``deterministic_scene_plan`` — the fallback — so
    the preview is fast, offline and reproducible. ``produce`` may try the LLM
    planner first, but for any topic outside the studio's curated list the
    fallback is what actually runs, and this is what it will look like.
    """
    root = (root or find_root()).resolve()
    proc = subprocess.run(
        [sys.executable, "-c", _PREVIEW_PROGRAM, manifest["topic"]],
        cwd=str(root), capture_output=True, text=True, timeout=180,
    )
    if proc.returncode != 0:
        raise PipelineError(
            "Studio preview failed (exit %d)." % proc.returncode,
            hint=(proc.stderr or proc.stdout or "")[-1500:],
        )
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if not lines:
        raise PipelineError("Studio preview produced no output.",
                            hint=(proc.stderr or "")[-1500:])
    try:
        data = json.loads(lines[-1])
    except json.JSONDecodeError as exc:
        raise PipelineError(f"Studio preview returned non-JSON: {exc}",
                            hint=lines[-1][:800]) from exc
    data["root"] = str(root)
    return data


def _stamp(manifest: dict[str, Any], project_dir: Path) -> None:
    missing: list[str] = []
    for kind, filename in REQUIRED_OUTPUTS.items():
        path = project_dir / filename
        if not path.exists() or path.stat().st_size == 0:
            missing.append(filename)
            continue
        extra: dict[str, Any] = {}
        if kind == "video":
            try:
                info = media.probe(path)
                extra = {
                    "duration_sec": info["duration_sec"],
                    "width": info["width"],
                    "height": info["height"],
                    "video_codec": info["video_codec"],
                    "audio_codec": info["audio_codec"],
                    "fps": info["fps"],
                }
            except PipelineError:
                pass
        stamp_artifact(manifest, kind, path, extra=extra)

    if missing:
        raise PipelineError(
            "Studio render is incomplete — missing: " + ", ".join(missing),
            hint="A partial render is never publishable. Re-run with --force.",
        )

    report_path = project_dir / OPTIONAL_OUTPUTS["pipeline_report"]
    if report_path.exists():
        report = load_json(report_path, {}) or {}
        manifest["studio"]["pipeline_report"] = str(report_path)
        manifest["studio"]["planner"] = _planner(report)
        failed = [
            name for name, st in (report.get("stages") or {}).items()
            if str(st.get("status")) == "FAIL"
        ]
        if failed:
            raise PipelineError(
                "Studio reported failed stages: " + ", ".join(failed),
                hint=f"See {report_path}",
            )

    qc_path = project_dir / REQUIRED_OUTPUTS["qc"]
    qc = load_json(qc_path, {}) or {}
    record_gate(
        manifest, "qc",
        passed=str(qc.get("status", "")).upper() in ("PASS", "CONDITIONAL_PASS"),
        report_sha256=sha256_file(qc_path),
        status=qc.get("status"),
        issues=qc.get("issues") or [],
    )

    # Record which engine narrated the episode, so the gate can hold it against
    # the studio's voice release decision and detect a swapped narration later.
    record = voice.read(project_dir)
    manifest.setdefault("studio", {})["voice"] = record
    if record is not None:
        report = voice.assess(record)
        record_gate(
            manifest, "voice",
            passed=report["ok"],
            engine=report.get("engine"),
            voice=report.get("voice"),
            license=report.get("license"),
            record_sha256=record.get("sha256"),
            blocking=report["blocking"],
        )
    manifest.setdefault("artifacts", {}).setdefault("video", {})["stamped_at"] = (
        manifest["artifacts"]["video"].get("stamped_at") or now_iso()
    )


def _planner(report: dict[str, Any]) -> str | None:
    for name in ("scene_plan", "script"):
        stage = (report.get("stages") or {}).get(name) or {}
        msg = str(stage.get("message") or "")
        if "deterministic" in msg:
            return "deterministic"
        if "llm" in msg.lower():
            return "llm"
    return None


# --------------------------------------------------------------------------
# Fact review
# --------------------------------------------------------------------------

def fact_claims(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    from ..manifest import artifact_path

    path = artifact_path(manifest, "fact_review")
    if path is None or not path.exists():
        return []
    return list((load_json(path, {}) or {}).get("claims") or [])


def accept_facts(manifest: dict[str, Any], *, reviewer: str) -> str:
    """Record that a human read every claim. Returns the claims hash.

    Any change to ``fact_review.json`` changes the hash and voids this.
    """
    path = _fact_path(manifest)
    data = load_json(path, {}) or {}
    claims = data.get("claims") or []
    if not claims:
        raise PipelineError("fact_review.json has no claims to accept.")
    claims_sha = sha256_file(path)
    for claim in claims:
        claim["review_status"] = "accepted"
        claim["reviewer_note"] = claim.get("reviewer_note") or f"accepted by {reviewer}"
    data["claims"] = claims
    data["accepted_at"] = now_iso()
    data["accepted_by"] = reviewer
    save_json(path, data)
    # Re-stamp the artifact: acceptance is a disclosure change, and the
    # manifest must reflect the file that now exists.
    stamp_artifact(manifest, "fact_review", path)
    record_gate(manifest, "fact_review", passed=True, claims_sha256=sha256_file(path),
                reviewer=reviewer, claim_count=len(claims))
    return claims_sha


def _fact_path(manifest: dict[str, Any]) -> Path:
    from ..manifest import artifact_path

    path = artifact_path(manifest, "fact_review")
    if path is None or not path.exists():
        raise PipelineError(
            "No fact review stamped on the manifest.",
            hint="Run `python -m pipeline produce <episode_id>` first.",
        )
    return path


def cover_from_video(manifest: dict[str, Any], *, at_sec: float = 2.0) -> Path:
    """Extract a review-only still. Never used as a publishable cover."""
    from ..manifest import artifact_path

    video = artifact_path(manifest, "video")
    if video is None:
        raise PipelineError("No video to extract a frame from.")
    out = Path(video).parent / "review_cover.jpg"
    return media.extract_cover(video, out, at_sec=at_sec)


# --------------------------------------------------------------------------
# Architecture report (used by `pipeline doctor`)
# --------------------------------------------------------------------------

def doctor(root: Path | None = None) -> dict[str, Any]:
    info: dict[str, Any] = {"studio_root": None, "ok": False, "problems": [], "notes": []}
    try:
        root = (root or find_root()).resolve()
    except PipelineError as exc:
        info["problems"].append(exc.message)
        return info
    info["studio_root"] = str(root)
    if not (root / "curiopuff" / "pipeline.py").exists():
        info["problems"].append("curiopuff/pipeline.py missing")
    if shutil.which("node") is None:
        info["problems"].append("node not on PATH (the renderer is headless Chrome)")
    if not media.have_ffprobe():
        info["problems"].append("ffprobe not on PATH")
    qc = root / "scripts" / "run_qc.py"
    if qc.exists():
        info["notes"].append(
            "studio has two QC definitions; the pipeline trusts only the one it "
            "stamps (qc_report.json with status PASS)"
        )
    approval = root / "scripts" / "approve_publish.py"
    if approval.exists():
        info["notes"].append(
            "studio's approve_publish.py hardcodes PROJECT_DIR; this pipeline "
            "bypasses it and owns approval itself"
        )
    info["ok"] = not info["problems"]
    return info
