"""Command line interface — the control plane.

    python -m pipeline init     <episode_id> [--from-sheet]
    python -m pipeline produce  <episode_id> [--force] [--dry-run]
    python -m pipeline validate <episode_id> [--json]
    python -m pipeline facts    <episode_id> [--accept]
    python -m pipeline review   <episode_id>
    python -m pipeline approve  <episode_id> --phrase "APPROVE YOUTUBE PRIVATE"
    python -m pipeline reject   <episode_id> --phrase REVISE --reason "..."
    python -m pipeline publish  <episode_id> --platform youtube [--dry-run]
    python -m pipeline status   [<episode_id>] [--json]
    python -m pipeline ledger   [--episode <episode_id>] [--json]
    python -m pipeline doctor
    python -m pipeline auth     youtube
    python -m pipeline migrate  <episode_id>

``produce`` never publishes. ``publish`` never renders. No command does both.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import brand, gate, ledger, manifest as mf, media, sheet, states, storyboard, voice
from .adapters import instagram as ig_adapter
from .adapters import studio as studio_adapter
from .adapters import youtube as yt_adapter
from .core import (
    BRAND_DIR,
    EPISODES_DIR,
    REPO_ROOT,
    GateBlocked,
    PipelineError,
    load_json,
    now_iso,
    save_json,
)

BRIEF_TEMPLATE = EPISODES_DIR / "_template" / "brief.md"
BRIEF_PLACEHOLDERS = (
    "<topic from sheet>",
    "<one sentence",
    "<key_points from sheet",
    "<sources from sheet",
    "<on-screen captions",
    "<mascot pose",
)


# --------------------------------------------------------------------------
# Output helpers
# --------------------------------------------------------------------------

class Out:
    GRN = "\033[32m"
    RED = "\033[31m"
    YEL = "\033[33m"
    DIM = "\033[2m"
    BOLD = "\033[1m"
    OFF = "\033[0m"

    def __init__(self, color: bool | None = None):
        self.color = sys.stdout.isatty() if color is None else color

    def _c(self, code: str, text: str) -> str:
        return f"{code}{text}{self.OFF}" if self.color else text

    def ok(self, text: str) -> None:
        print(self._c(self.GRN, "  PASS ") + text)

    def no(self, text: str) -> None:
        print(self._c(self.RED, "  FAIL ") + text)

    def warn(self, text: str) -> None:
        print(self._c(self.YEL, "  WARN ") + text)

    def head(self, text: str) -> None:
        print(self._c(self.BOLD, text))

    def dim(self, text: str) -> None:
        print(self._c(self.DIM, text))

    def bullet(self, text: str) -> None:
        print("   • " + text)


OUT = Out()


def _emit(data: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, indent=2, ensure_ascii=False))


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def _print_check(check: dict[str, Any]) -> None:
    text = f"{check['id']}: {check['detail']}"
    if check.get("warn"):
        OUT.warn(text)
    elif check.get("ok"):
        OUT.ok(text)
    else:
        OUT.no(text)


def _fail(exc: Exception) -> int:
    if isinstance(exc, GateBlocked):
        OUT.head(f"\nBLOCKED: {exc.message}")
        for check in exc.checks:
            if not check["ok"] or check.get("warn"):
                _print_check(check)
        return 2
    if isinstance(exc, PipelineError):
        OUT.head(f"\nERROR: {exc.message}")
        if exc.hint:
            OUT.dim(f"  {exc.hint}")
        return 1
    raise exc


# --------------------------------------------------------------------------
# Sheet projection
# --------------------------------------------------------------------------

def _sheet_status(manifest: dict[str, Any]) -> str:
    state = manifest["state"]
    approvals = manifest.get("approvals") or {}
    publishes = manifest.get("publishes") or {}
    if state == "published":
        yt = bool((publishes.get("youtube") or {}).get("video_id"))
        igp = bool((publishes.get("instagram") or {}).get("media_id"))
        if yt and igp:
            return "published_both"
        if yt:
            return "published_youtube_private"
        if igp:
            return "published_instagram"
        return "published_both"
    if state == "approved":
        yt = bool(approvals.get("youtube"))
        igp = bool(approvals.get("instagram"))
        if yt and igp:
            return "approved_both"
        if yt:
            return "approved_youtube_private"
        if igp:
            return "approved_instagram"
        return "needs_review"
    return sheet.STATE_TO_STATUS.get(state, "pending")


def _sync_sheet(manifest: dict[str, Any], *, note: str | None = None) -> None:
    try:
        status = _sheet_status(manifest)
        sheet.set_status(manifest["episode_id"], status, note=note)
    except PipelineError as exc:
        OUT.warn(f"topic sheet not updated: {exc.message}")


def _ledger(manifest: dict[str, Any], event: str, *, platform: str | None = None,
            data: dict[str, Any] | None = None) -> dict[str, Any]:
    content = ((manifest.get("artifacts") or {}).get("video") or {}).get("sha256") or ""
    return ledger.append({
        "event": event,
        "episode_id": manifest["episode_id"],
        "platform": platform,
        "content_sha256": content,
        "idempotency_key": ledger.idempotency_key(
            manifest["episode_id"], event, platform, content
        ),
        "state": manifest.get("state"),
        "data": data or {},
    })


def _advance(manifest: dict[str, Any], target: str, *, reason: str = "") -> None:
    states.transition(manifest, target, reason=reason)
    mf.save(manifest)


def _block(manifest: dict[str, Any], reason: str, report: dict[str, Any] | None = None) -> None:
    states.transition(manifest, states.BLOCKED, reason=reason)
    manifest["state_reason"] = reason
    mf.save(manifest)
    _ledger(manifest, "blocked", data={"reason": reason})
    _sync_sheet(manifest, note=reason[:200])


# --------------------------------------------------------------------------
# init
# --------------------------------------------------------------------------

def _brief_is_complete(path: Path) -> tuple[bool, str]:
    if not path.exists():
        return False, f"brief.md missing at {path}"
    text = path.read_text(encoding="utf-8")
    for marker in BRIEF_PLACEHOLDERS:
        if marker in text:
            return False, f"brief.md still contains the placeholder {marker!r}"
    return True, "brief.md is complete"


def cmd_init(args: argparse.Namespace) -> int:
    episode_id = args.episode_id
    existing = mf.manifest_path(episode_id)
    if existing.exists():
        raise PipelineError(
            f"{episode_id} already has a manifest.",
            hint="Use `python -m pipeline status` to inspect it.",
        )

    row = sheet.row(episode_id)
    if row is None:
        raise PipelineError(
            f"{episode_id} is not in topics/topics.xlsx.",
            hint="Add the row first; the pipeline will not invent a topic.",
        )
    topic = str(row.get("topic") or "").strip()
    title = str(row.get("working_title") or "").strip()
    sources = row["_sources"]
    if not topic or not sources:
        raise PipelineError(
            f"Sheet row for {episode_id} is missing "
            f"{'topic' if not topic else 'sources'}.",
            hint="Fill the row before producing; unstated facts are never invented.",
        )

    doc = mf.new(episode_id, topic=topic, working_title=title or topic,
                 sources=sources, key_points=row["_key_points"])
    if args.project:
        doc["studio"]["project"] = args.project

    episode_dir = EPISODES_DIR / episode_id
    episode_dir.mkdir(parents=True, exist_ok=True)
    brief = episode_dir / "brief.md"
    if not brief.exists():
        if BRIEF_TEMPLATE.exists():
            text = BRIEF_TEMPLATE.read_text(encoding="utf-8")
            text = (text.replace("<episode_id>", episode_id)
                        .replace("<topic from sheet>", topic)
                        .replace("<working_title — provisional YouTube title, ≤ 70 chars>", title)
                        .replace("<key_points from sheet — 2–4 points>", "\n".join(f"- {k}" for k in row["_key_points"]))
                        .replace("<sources from sheet — every factual claim must map to one of these>", "\n".join(f"- {s}" for s in sources)))
            brief.write_text(text, encoding="utf-8")
        else:
            brief.write_text(f"# Episode brief — {episode_id}\n\nTopic: {topic}\n", encoding="utf-8")

    mf.save(doc)
    _ledger(doc, "manifest_created", data={"topic": topic, "sources": sources})
    _sync_sheet(doc, note=f"manifest created {now_iso()}")

    OUT.head(f"Initialised {episode_id}")
    OUT.bullet(f"manifest: {_rel(mf.manifest_path(episode_id))}")
    OUT.bullet(f"brief:    {_rel(brief)}")
    complete, why = _brief_is_complete(brief)
    if complete:
        OUT.ok(why)
    else:
        OUT.warn(why)
        OUT.dim("  Fill the brief, then run: python -m pipeline produce " + episode_id)
    return 0


# --------------------------------------------------------------------------
# preview — inspect the plan before spending a render on it
# --------------------------------------------------------------------------

def cmd_preview(args: argparse.Namespace) -> int:
    doc = mf.load(args.episode_id)
    episode_id = doc["episode_id"]
    root = Path(args.studio_root) if args.studio_root else None

    data = studio_adapter.preview(doc, root=root)
    plan, script = data["plan"], data.get("script") or {}
    report = storyboard.lint(plan, script)
    cuts = storyboard.timeline(plan)

    out_path = EPISODES_DIR / episode_id / "storyboard.json"
    save_json(out_path, {
        "generated_at": now_iso(),
        "episode_id": episode_id,
        "planner": plan.get("planner"),
        "note": "preview only — not an artifact, not approved, nothing rendered",
        "plan": plan,
        "script": script,
        "lint": report,
    })

    if args.json:
        _emit({"episode_id": episode_id, "report": report, "timeline": cuts,
               "storyboard": str(out_path)}, True)
        return 0 if report["ok"] else 2

    OUT.head(f"Storyboard preview — {episode_id}  "
             f"({plan.get('planner') or 'unknown'} planner, nothing rendered)")
    OUT.bullet(f"topic:   {plan.get('topic')}")
    OUT.bullet(f"total:   {report['total_duration_estimate']}s  "
               f"{report['total_word_count']} words  {report['scenes']} scenes")
    if plan.get("planner") == "deterministic":
        OUT.warn("this is the fallback template, not a plan for this topic")

    OUT.head("\nCut sheet")
    for cut in cuts:
        OUT.head(f"  {cut['start']:5.1f}–{cut['end']:5.1f}s  {cut['type']}")
        OUT.bullet(f"narration: {cut['narration']}")
        OUT.bullet(f"caption:   {cut['caption']}")
        visual = cut.get("visual") or {}
        if visual:
            OUT.bullet("visual:    " + json.dumps(visual, ensure_ascii=False))

    OUT.head("\nLint")
    for check in report["checks"]:
        _print_check(check)

    OUT.head("\n" + ("STORYBOARD PASS" if report["ok"] else
                     f"STORYBOARD BLOCKED — {len(report['blocking'])} problem(s)"))
    OUT.dim(f"  written: {_rel(out_path)}")
    if not report["ok"]:
        OUT.dim("  A fallback plan like this must be replaced before rendering. "
                "Ask the operator for a topic-specific scene plan.")
    return 0 if report["ok"] else 2


# --------------------------------------------------------------------------
# produce
# --------------------------------------------------------------------------

def cmd_produce(args: argparse.Namespace) -> int:
    doc = mf.load(args.episode_id)
    episode_id = doc["episode_id"]

    brief = EPISODES_DIR / episode_id / "brief.md"
    complete, why = _brief_is_complete(brief)
    if not complete:
        raise PipelineError(why, hint="The render will not start on an unfinished brief.")

    root = Path(args.studio_root) if args.studio_root else None

    # A dry run is a preview of a command line. It must not touch state.
    if args.dry_run:
        plan = studio_adapter.produce(doc, root=root, dry_run=True)
        _emit({**plan, "episode_id": episode_id, "state": doc["state"]}, args.json)
        if not args.json:
            OUT.head("Dry run — nothing was rendered, nothing changed")
            OUT.bullet(f"state:   {doc['state']}")
            OUT.bullet(f"studio:  {plan['root']}")
            OUT.bullet(f"project: {plan['project']}")
            OUT.bullet("command: " + " ".join(plan["command"]))
            if plan.get("existing_video"):
                OUT.ok(f"existing render: {plan['existing_video']}")
        return 0

    if doc["state"] in (states.BLOCKED, states.FAILED):
        resume = doc.get("resume_state") or states.BRIEFED
        previous = doc["state"]
        _advance(doc, resume, reason="operator retry")
        OUT.dim(f"resumed from {previous} -> {resume}")

    if doc["state"] == states.PLANNED:
        _advance(doc, states.BRIEFED, reason="brief complete")

    if doc["state"] == states.BRIEFED:
        _advance(doc, states.RENDERING, reason="studio invoked")

    plan = studio_adapter.produce(doc, root=root, force=args.force, log_path=None)

    if doc["state"] == states.RENDERING:
        _advance(doc, states.RENDERED, reason="studio render complete")

    report = gate.check(doc, require_facts=False, persist=True)
    if not report["ok"]:
        _block(doc, "artifact validation failed after render", report)
        if args.json:
            _emit(report, True)
        raise GateBlocked("The render landed but did not pass the artifact gate.",
                          checks=report["checks"])

    _advance(doc, states.VALIDATED, reason="artifact gate passed")
    _ledger(doc, "rendered", data={"video_sha256": report["video_sha256"],
                                   "planner": doc.get("studio", {}).get("planner")})
    _sync_sheet(doc, note=f"render validated {now_iso()}")

    if args.json:
        _emit({"episode_id": episode_id, "state": doc["state"],
               "video_sha256": report["video_sha256"], "gate": report}, True)
    else:
        OUT.head(f"Rendered {episode_id}")
        OUT.bullet(f"state:    {doc['state']}")
        OUT.bullet(f"sha256:   {str(report['video_sha256'])[:16]}…")
        OUT.bullet(f"planner:  {doc.get('studio', {}).get('planner') or 'unknown'}")
        for check in report["checks"]:
            _print_check(check)
        if doc.get("studio", {}).get("planner") == "deterministic":
            OUT.warn("planner was deterministic — the scene plan came from the "
                     "fallback template, not the topic. Review the storyboard.")
        OUT.dim(f"\n  Next: python -m pipeline facts {episode_id}")
    return 0


# --------------------------------------------------------------------------
# validate
# --------------------------------------------------------------------------

def cmd_validate(args: argparse.Namespace) -> int:
    doc = mf.load(args.episode_id)
    report = gate.check(doc, require_facts=not args.skip_facts)
    if args.json:
        _emit(report, True)
    else:
        OUT.head(f"Offline validation — {doc['episode_id']} ({doc['state']})")
        for check in report["checks"]:
            _print_check(check)
        OUT.head("\n" + ("GATE PASS" if report["ok"] else
                         f"GATE BLOCKED — {len(report['blocking'])} failure(s)"))
    return 0 if report["ok"] else 2


# --------------------------------------------------------------------------
# facts
# --------------------------------------------------------------------------

def cmd_facts(args: argparse.Namespace) -> int:
    doc = mf.load(args.episode_id)
    claims = studio_adapter.fact_claims(doc)
    if not claims:
        raise PipelineError(
            "No fact review found for this episode.",
            hint=f"Run `python -m pipeline produce {doc['episode_id']}` first.",
        )

    if not args.accept:
        OUT.head(f"{len(claims)} claim(s) to review — {doc['episode_id']}")
        for claim in claims:
            flags = ", ".join(claim.get("flags") or []) or "none"
            OUT.head(f"\n  [{claim.get('scene')}] {claim.get('claim')}")
            OUT.bullet(f"caption:     {claim.get('caption')}")
            OUT.bullet(f"risk:        {claim.get('risk')}   source needed: "
                       f"{claim.get('source_needed')}   flags: {flags}")
            if claim.get("density_warning"):
                OUT.bullet(f"density:     {claim.get('density_reason')}")
        OUT.head("\n  Sources on the manifest:")
        for src in doc.get("sources") or []:
            OUT.bullet(src)
        accepted = mf.gate_passed(doc, "fact_review")
        OUT.head("\n" + ("Facts already accepted." if accepted else
                         "Not accepted. Read every claim above, then run:"))
        if not accepted:
            OUT.dim(f"  python -m pipeline facts {doc['episode_id']} --accept")
        return 0

    sha = studio_adapter.accept_facts(doc, reviewer=args.reviewer)
    if doc["state"] == states.VALIDATED:
        report = gate.check(doc, require_facts=True, persist=True)
        if report["ok"]:
            _advance(doc, states.REVIEW_READY, reason="facts accepted, gate passed")
            _sync_sheet(doc, note=f"facts accepted {now_iso()}")
        else:
            _block(doc, "gate failed after facts were accepted", report)
            mf.save(doc)
            raise GateBlocked("Facts accepted, but the gate still blocks.",
                              checks=report["checks"])
    else:
        mf.save(doc)
    _ledger(doc, "facts_accepted", data={"claims_sha256": sha,
                                         "reviewer": args.reviewer})
    OUT.head(f"Facts accepted for {doc['episode_id']} ({len(claims)} claims)")
    OUT.bullet(f"claims sha256: {sha[:16]}…")
    OUT.bullet(f"state:         {doc['state']}")
    if doc["state"] == states.REVIEW_READY:
        OUT.dim(f"\n  Next: python -m pipeline review {doc['episode_id']}")
    return 0


# --------------------------------------------------------------------------
# review
# --------------------------------------------------------------------------

def cmd_review(args: argparse.Namespace) -> int:
    doc = mf.load(args.episode_id)
    episode_id = doc["episode_id"]
    report = gate.check(doc, require_facts=True)

    video = mf.artifact_path(doc, "video")
    meta_path = mf.artifact_path(doc, "metadata")
    meta = (load_json(meta_path, {}) or {}) if meta_path else {}
    yt = meta.get("youtube") or meta
    igp = meta.get("instagram") or {}
    approval = next((a for a in (doc.get("approvals") or {}).values() if a), None)
    video_info = media.probe(video) if video and video.exists() else {}

    OUT.head(f"Review package — {episode_id}")
    OUT.bullet(f"state:    {doc['state']}   gate: {'PASS' if report['ok'] else 'BLOCKED'}")
    OUT.bullet(f"video:    {video}")
    OUT.bullet(f"sha256:   {str(report['video_sha256'])[:32]}…")
    if video_info:
        OUT.bullet(f"media:    {video_info['width']}x{video_info['height']}, "
                   f"{video_info.get('duration_sec')}s, {video_info.get('fps')} fps, "
                   f"{video_info['video_codec']}/{video_info['audio_codec']}")
    OUT.head("\n  YouTube")
    OUT.bullet(f"title:       {yt.get('title')}  ({len(str(yt.get('title') or ''))} chars)")
    OUT.bullet(f"description: {str(yt.get('description') or '')[:200]}")
    OUT.bullet(f"tags:        {', '.join(str(t) for t in (yt.get('tags') or []))}")
    if igp:
        OUT.head("\n  Instagram")
        OUT.bullet(f"caption:  {str(igp.get('caption') or '')[:220]}")
        OUT.bullet(f"cover:    " + (
            f"thumbOffsetMs={igp.get('thumbOffsetMs')}" if igp.get("thumbOffsetMs") is not None
            else f"coverUrl={igp.get('coverUrl')}"))
    OUT.head("\n  Sources")
    for src in doc.get("sources") or []:
        OUT.bullet(src)
    OUT.head("\n  Claims")
    for claim in studio_adapter.fact_claims(doc):
        OUT.bullet(f"[{claim.get('scene')}] ({claim.get('risk')}) {claim.get('claim')}")

    if not report["ok"]:
        OUT.head("\nBlocking checks")
        for check in report["blocking"]:
            OUT.no(f"{check['id']}: {check['detail']}")
        OUT.dim(f"\n  Fix the above, then re-run review.")
        if not mf.gate_passed(doc, "fact_review"):
            OUT.dim(f"  Facts are not accepted: python -m pipeline facts {episode_id}")
        return 2

    if doc["state"] == states.VALIDATED:
        _advance(doc, states.REVIEW_READY, reason="gate passed with facts accepted")
        _sync_sheet(doc, note=f"review ready {now_iso()}")

    if approval:
        OUT.head("\n  Already approved")
        OUT.bullet(f"{approval['phrase']} at {approval['at']} "
                   f"(bound to {str(approval['content_sha256'])[:12]}…)")
        OUT.dim("  Any change to the render or metadata voids this approval.")
    else:
        OUT.head("\n  Reply with exactly one of:")
        for phrase in ("APPROVE YOUTUBE PRIVATE", "APPROVE INSTAGRAM", "APPROVE BOTH",
                       "REJECT", "REVISE"):
            print("    " + phrase)
        OUT.dim("\n  A plain 'yes' or 'ok' is never an approval.")
        OUT.dim(f"  Then: python -m pipeline approve {episode_id} --phrase \"...\"")
    return 0


# --------------------------------------------------------------------------
# approve / reject
# --------------------------------------------------------------------------

def cmd_approve(args: argparse.Namespace) -> int:
    doc = mf.load(args.episode_id)
    platform = args.platform
    phrase = args.phrase
    if not phrase:
        raise PipelineError(
            "An approval needs the operator's exact phrase.",
            hint="One of: APPROVE YOUTUBE PRIVATE | APPROVE INSTAGRAM | APPROVE BOTH",
        )
    if not platform:
        targets = sorted(mf.phrase_platforms(phrase))
        if not targets:
            raise PipelineError(f"{phrase!r} is not a recognised approval phrase.")
        platform = targets[0] if len(targets) == 1 else None

    if doc["state"] not in (states.REVIEW_READY, states.APPROVED):
        raise PipelineError(
            f"Cannot approve: {doc['episode_id']} is {doc['state']!r}, "
            "not review_ready.",
            hint=f"Run `python -m pipeline review {doc['episode_id']}` first.",
        )

    platforms = sorted(mf.phrase_platforms(phrase)) if platform is None else [platform]
    results = []
    for target in platforms:
        result = gate.approve(doc, phrase=phrase, platform=target,
                             reviewer=args.reviewer)
        results.append(result)
        _ledger(doc, "approval", platform=target,
                data={"phrase": mf.normalise_phrase(phrase),
                      "content_sha256": result["approval"]["content_sha256"]})

    if doc["state"] == states.REVIEW_READY:
        _advance(doc, states.APPROVED, reason=f"{mf.normalise_phrase(phrase)} by {args.reviewer}")
    mf.save(doc)
    _sync_sheet(doc, note=f"{mf.normalise_phrase(phrase)} {now_iso()}")

    OUT.head(f"Approved {', '.join(platforms)} for {doc['episode_id']}")
    OUT.bullet(f"phrase:  {mf.normalise_phrase(phrase)}")
    OUT.bullet(f"bound:   {str(results[0]['approval']['content_sha256'])[:16]}…")
    OUT.bullet(f"state:   {doc['state']}")
    for target in platforms:
        OUT.dim(f"\n  Next: python -m pipeline publish {doc['episode_id']} "
                f"--platform {target} --dry-run")
    return 0


def cmd_reject(args: argparse.Namespace) -> int:
    doc = mf.load(args.episode_id)
    phrase = mf.normalise_phrase(args.phrase or "")
    if not mf.is_rejection_phrase(phrase):
        raise PipelineError(
            f"{phrase!r} is not a rejection phrase.",
            hint="Use REJECT or REVISE.",
        )
    reason = (args.reason or "").strip()
    if not reason:
        raise PipelineError("A rejection needs a reason so the next attempt can fix it.")

    mf.clear_approvals(doc, reason=f"{phrase}: {reason}")
    doc["state_reason"] = f"{phrase}: {reason}"
    mf.save(doc)
    _ledger(doc, "rejection", data={"phrase": phrase, "reason": reason})
    _sync_sheet(doc, note=f"{phrase}: {reason[:160]}")
    OUT.head(f"Recorded {phrase} for {doc['episode_id']}")
    OUT.bullet(f"reason: {reason}")
    OUT.bullet("state unchanged; all approvals void")
    return 0


# --------------------------------------------------------------------------
# publish
# --------------------------------------------------------------------------

def _confirm_publish(manifest_doc: dict[str, Any], platform: str,
                     interactive: bool) -> str:
    """Two deliberate acts, or nothing happens."""
    if not interactive:
        raise PipelineError(
            "A real publish needs the typed confirmation PUBLISH.",
            hint=f"python -m pipeline publish {manifest_doc['episode_id']} "
                 f"--platform {platform} --confirm PUBLISH",
        )
    print("\nThis will upload to " + platform + " and cannot be undone by the pipeline.")
    print("Type PUBLISH to continue (anything else aborts): ", end="", flush=True)
    answer = sys.stdin.readline().strip()
    if answer != "PUBLISH":
        raise PipelineError("Aborted — confirmation did not match.")
    return "interactive"


def cmd_publish(args: argparse.Namespace) -> int:
    doc = mf.load(args.episode_id)
    episode_id = doc["episode_id"]
    platform = args.platform

    if platform not in ("youtube", "instagram"):
        raise PipelineError(f"Unknown platform {platform!r}.")

    pre_publish_states = {states.VALIDATED, states.REVIEW_READY,
                          states.APPROVED, states.PUBLISHED}
    if doc["state"] not in pre_publish_states:
        raise PipelineError(
            f"Cannot publish: {episode_id} is {doc['state']!r}.",
            hint=f"Run `python -m pipeline review {episode_id}` first.",
        )

    report = gate.require(doc)

    if platform == "instagram" and not (doc.get("publishes") or {}).get("youtube"):
        raise PipelineError(
            "Instagram is locked until a YouTube-private publish exists.",
            hint="First-run policy: publish YouTube private, review it, then Instagram.",
        )

    adapter = yt_adapter if platform == "youtube" else ig_adapter

    # A dry run is a *preview*: it needs a passing gate, not an approval, and
    # it must be usable before the human has decided anything.
    if args.dry_run:
        payload = adapter.dry_run(doc)
        OUT.head(f"Dry run — {platform}, zero network calls")
        _emit(payload, args.json)
        if not args.json:
            for key, value in payload.items():
                if key == "payload":
                    OUT.head("\n  request body")
                    print(json.dumps(value, indent=4, ensure_ascii=False))
                else:
                    OUT.bullet(f"{key}: {value}")
            ok, detail = mf.approval_valid(doc, platform)
            OUT.head("\n  approval")
            OUT.bullet("valid — " + detail if ok else "not yet — " + detail)
            OUT.dim("\n  Nothing was uploaded.")
        return 0

    if doc["state"] != states.APPROVED:
        raise PipelineError(
            f"Cannot publish: {episode_id} is {doc['state']!r}, expected approved.",
            hint=f"Run `python -m pipeline approve {episode_id} "
                 f"--phrase \"APPROVE {platform.upper()}" +
                 (" PRIVATE\"" if platform == "youtube" else "\""),
        )

    approval = gate.verify_approval(doc, platform)

    content_sha = report["video_sha256"] or ""
    key = ledger.idempotency_key(episode_id, f"{platform}_publish", platform, content_sha)
    prior = ledger.has(key)
    if prior and not args.force:
        raise PipelineError(
            f"This exact render was already published to {platform} at {prior.get('ts')}.",
            hint="Publishing again would create a duplicate. Nothing was uploaded.",
        )
    if prior and args.force and not args.force_reason:
        raise PipelineError(
            "--force needs --force-reason so the ledger records why.",
            hint="For example: --force-reason \"previous upload deleted manually\"",
        )

    if args.confirm is not None:
        if args.confirm != "PUBLISH":
            raise PipelineError(
                "--confirm must be exactly PUBLISH.",
                hint="Anything else aborts, by design.",
            )
        confirmation = "flag"
    else:
        confirmation = _confirm_publish(doc, platform, interactive=True)

    OUT.head(f"Publishing {episode_id} to {platform}…")
    OUT.bullet(f"approval: {approval['phrase']} by {approval.get('reviewer')}")
    OUT.bullet(f"sha256:   {content_sha[:16]}…")

    if platform == "youtube":
        result = yt_adapter.publish(doc)
        receipt = yt_adapter.receipt_from(doc, result)
    else:
        result = ig_adapter.publish(doc, fresh_container=args.fresh_ig_container)
        receipt = dict(result)

    receipt.update({
        "published_at": now_iso(),
        "confirmation": confirmation,
        "approval_phrase": approval["phrase"],
        "approved_at": approval["at"],
        "approved_by": approval.get("reviewer"),
    })
    doc.setdefault("publishes", {})[platform] = receipt

    ledger.append({
        "event": f"{platform}_publish",
        "episode_id": episode_id,
        "platform": platform,
        "content_sha256": content_sha,
        "idempotency_key": key,
        "data": {k: v for k, v in receipt.items() if k != "approval_phrase"} | {
            "approval_phrase": approval["phrase"],
            "force": bool(args.force),
            "force_reason": args.force_reason,
        },
    })

    approved_platforms = [p for p, a in (doc.get("approvals") or {}).items() if a]
    published = [p for p in approved_platforms
                 if (doc.get("publishes") or {}).get(p, {}).get("media_id")
                 or (doc.get("publishes") or {}).get(p, {}).get("video_id")]
    if len(published) == len(approved_platforms):
        states.transition(doc, states.PUBLISHED, reason="all approved platforms published")
    mf.save(doc)
    _sync_sheet(doc, note=f"{platform} published {now_iso()}")

    OUT.head(f"\nPublished to {platform}")
    if platform == "youtube":
        OUT.bullet(f"video id: {receipt.get('video_id')}")
        OUT.bullet(f"studio:   {receipt.get('studio_url')}")
        OUT.bullet(f"privacy:  {receipt.get('privacy')} "
                   "(public needs a separate, later approval)")
    else:
        OUT.bullet(f"media id: {receipt.get('media_id')}")
        OUT.bullet(f"permalink: {receipt.get('permalink')}")
    OUT.bullet(f"state:    {doc['state']}")
    return 0


# --------------------------------------------------------------------------
# status / ledger / doctor
# --------------------------------------------------------------------------

def _status_row(doc: dict[str, Any]) -> dict[str, Any]:
    video = (doc.get("artifacts") or {}).get("video") or {}
    approvals = doc.get("approvals") or {}
    publishes = doc.get("publishes") or {}
    return {
        "episode_id": doc["episode_id"],
        "state": doc["state"],
        "sheet_status": _sheet_status(doc),
        "video_sha256": video.get("sha256"),
        "duration_sec": video.get("duration_sec"),
        "youtube": (publishes.get("youtube") or {}).get("video_id"),
        "instagram": (publishes.get("instagram") or {}).get("media_id"),
        "approved": [p for p, a in approvals.items() if a],
        "facts": mf.gate_passed(doc, "fact_review"),
        "reason": doc.get("state_reason"),
    }


def cmd_status(args: argparse.Namespace) -> int:
    if args.episode_id:
        doc = mf.load(args.episode_id)
        _emit(_status_row(doc), args.json)
        if not args.json:
            row = _status_row(doc)
            OUT.head(f"{row['episode_id']}")
            for key, value in row.items():
                if key == "episode_id":
                    continue
                OUT.bullet(f"{key}: {value}")
            OUT.head("\nHistory")
            for entry in doc.get("history") or []:
                print(f"  {entry.get('at')}  {entry.get('from')} -> {entry.get('to')}"
                      + (f"   ({entry.get('reason')})" if entry.get("reason") else ""))
        return 0

    rows = []
    for path in sorted(EPISODES_DIR.glob("*/episode.json")):
        try:
            rows.append(_status_row(load_json(path, {}) or {}))
        except PipelineError:
            continue

    if args.json:
        _emit({"episodes": rows, "sheet": [r["episode_id"] for r in sheet.rows()]}, True)
        return 0

    OUT.head("Episodes")
    if not rows:
        OUT.dim("  none yet — python -m pipeline init <episode_id>")
    for row in rows:
        mark = {"published": "●", "approved": "◆", "review_ready": "◐",
                "blocked": "x", "failed": "x"}.get(row["state"], "○")
        print(f"  {mark} {row['episode_id']:<28} {row['state']:<13} "
              f"{row['sheet_status']:<26} "
              f"{(row['video_sha256'] or '')[:10]:<10} "
              f"yt={row['youtube'] or '-'} ig={row['instagram'] or '-'}")
        if row.get("reason"):
            OUT.dim(f"      {row['reason'][:110]}")

    OUT.head("\nTopic sheet")
    try:
        for record in sheet.rows():
            print(f"  {record['episode_id']:<28} {record['status']:<26} "
                  f"priority {record['_priority']}")
    except PipelineError as exc:
        OUT.warn(exc.message)

    OUT.head("\nLedger")
    events = ledger.read()
    OUT.dim(f"  {len(events)} events, "
            f"{sum(1 for e in events if e.get('event', '').endswith('_publish'))} publish(es)")
    problems = ledger.verify_chain(events)
    if problems:
        for problem in problems:
            OUT.no(problem)
    return 0


def cmd_ledger(args: argparse.Namespace) -> int:
    events = ledger.for_episode(args.episode) if args.episode else ledger.read()
    if args.json:
        _emit(events, True)
        return 0
    if not events:
        OUT.dim("  ledger is empty")
        return 0
    for event in events:
        sha = str(event.get("content_sha256") or "")[:10]
        print(f"  {event.get('ts')}  {event.get('episode_id'):<28} "
              f"{event.get('event'):<20} {str(event.get('platform') or '-'):<10} {sha}")
    problems = ledger.verify_chain(events)
    if problems:
        OUT.head("\nIntegrity problems")
        for problem in problems:
            OUT.no(problem)
        return 2
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    info: dict[str, Any] = {"checks": [], "notes": []}

    def check(ident: str, ok: bool, detail: str) -> None:
        info["checks"].append({"id": ident, "ok": ok, "detail": detail})

    check("python", sys.version_info >= (3, 10), sys.version.split()[0])
    check("ffprobe", media.have_ffprobe(), "media verification available"
          if media.have_ffprobe() else "ffprobe missing — the gate cannot measure")
    check("topics.xlsx", (REPO_ROOT / "topics" / "topics.xlsx").exists(),
          "topic sheet present")
    try:
        rows = sheet.rows()
        check("sheet:schema", True, f"{len(rows)} row(s)")
    except PipelineError as exc:
        rows = []
        check("sheet:schema", False, exc.message)
    check("style-bible", (BRAND_DIR / "curiopuff_style_bible.md").exists(),
          "brand rules present")
    try:
        policy = voice.load_policy()
        check("voice:policy", True,
              "allowed " + "/".join(policy["allowed_engines"]) +
              "; blocked " + "/".join(policy["blocked_engines"]))
    except PipelineError as exc:
        check("voice:policy", False, exc.message)
    check("ledger", not ledger.verify_chain(), f"{len(ledger.read())} event(s)")

    studio = studio_adapter.doctor()
    info["studio"] = studio
    check("studio", studio["ok"], studio.get("studio_root") or
          "; ".join(studio.get("problems") or []))
    info["notes"].extend(studio.get("notes") or [])

    if studio.get("studio_root"):
        try:
            brand_report = brand.verify(Path(studio["studio_root"]))
            info["brand"] = {k: v for k, v in brand_report.items() if k != "palette"}
            check("brand:drift", brand_report["ok"], brand.summary(brand_report))
        except PipelineError as exc:
            check("brand:drift", False, exc.message)
        decision = Path(studio["studio_root"]) / "docs" / "voice_release_decision.md"
        if decision.exists():
            info["notes"].append(
                "studio voice decision: Edge-TTS en-US-JennyNeural is "
                "approved_for_publish=false — the gate blocks it"
            )

    check("creds:youtube", yt_adapter.credentials_present(),
          "youtube credentials present (contents not inspected)")
    check("creds:instagram", ig_adapter.credentials_present(),
          "meta credentials present (contents not inspected)")

    try:
        import openpyxl  # noqa: F401
        check("openpyxl", True, "topic sheet readable")
    except ImportError:
        check("openpyxl", False, "pip install openpyxl")
    try:
        import googleapiclient  # noqa: F401
        check("youtube-sdk", True, "google-api-python-client installed")
    except ImportError:
        check("youtube-sdk", False,
              "pip install google-api-python-client google-auth google-auth-oauthlib")

    episodes = list(EPISODES_DIR.glob("*/episode.json"))
    check("episodes", bool(episodes), f"{len(episodes)} manifest(s)")

    if args.json:
        _emit(info, True)
        return 0 if all(c["ok"] or c["id"].startswith("creds") for c in info["checks"]) else 2

    OUT.head("Environment")
    for c in info["checks"]:
        (OUT.ok if c["ok"] else OUT.no)(f"{c['id']}: {c['detail']}")
    for note in info["notes"]:
        OUT.warn(note)
    OUT.head("\nStates")
    OUT.dim(states.describe())
    return 0 if all(c["ok"] for c in info["checks"] if not c["id"].startswith("creds")) else 2


def cmd_auth(args: argparse.Namespace) -> int:
    if args.provider != "youtube":
        raise PipelineError("Only `auth youtube` is implemented.")
    path = yt_adapter.auth()
    OUT.ok(f"wrote {path} (0600)")
    return 0


# --------------------------------------------------------------------------
# migrate: legacy state.json -> episode.json
# --------------------------------------------------------------------------

def cmd_migrate(args: argparse.Namespace) -> int:
    episode_id = args.episode_id
    if mf.manifest_path(episode_id).exists():
        raise PipelineError(f"{episode_id} already has an episode.json — nothing to migrate.")
    legacy_path = mf.state_path(episode_id)
    if not legacy_path.exists():
        raise PipelineError(f"No legacy state.json for {episode_id}.")

    legacy = load_json(legacy_path, {}) or {}
    if legacy.get("_generated_by"):
        raise PipelineError(
            f"{legacy_path.name} is a projection generated from a manifest, "
            "not legacy state.",
            hint="It is written by episode.json and is not a migration source. "
                 "Restore the original state.json from git if you need to migrate.",
        )
    row = sheet.row(episode_id)
    if row is None:
        raise PipelineError(f"{episode_id} is not in the topic sheet; cannot migrate.")

    doc = mf.new(episode_id, topic=str(row.get("topic") or ""),
                 working_title=str(row.get("working_title") or ""),
                 sources=row["_sources"], key_points=row["_key_points"])

    if args.project:
        doc["studio"]["project"] = args.project

    # Carry over any artifacts the legacy state recorded, re-hashing from disk.
    for legacy_key, kind in (("video", "video"), ("sidecar", "metadata"), ("cover", "cover")):
        entry = (legacy.get("artifacts") or {}).get(legacy_key) or {}
        path = entry.get("path")
        if path and Path(path).exists():
            try:
                mf.stamp_artifact(doc, kind, Path(path))
            except PipelineError:
                pass

    old_status = str(legacy.get("status") or "").lower()
    target = {
        "brief_ready": states.BRIEFED,
        "sent_to_arena": states.BRIEFED,
        "rendering": states.RENDERING,
        "render_complete": states.RENDERED,
        "downloaded": states.VALIDATED,
        "needs_review": states.REVIEW_READY,
        "failed": states.FAILED,
        "blocked": states.BLOCKED,
    }.get(old_status, states.PLANNED)
    if target == states.FAILED:
        states.transition(doc, states.FAILED, reason="migrated from legacy state.json")
    elif target == states.BLOCKED:
        states.transition(doc, states.BLOCKED, reason="migrated from legacy state.json")
    else:
        for step in (states.BRIEFED, states.RENDERING, states.RENDERED,
                     states.VALIDATED, states.REVIEW_READY):
            if doc["state"] == target:
                break
            states.transition(doc, step, reason="migrated from legacy state.json")
            if step == target:
                break

    doc["legacy_state"] = legacy
    mf.save(doc)
    _ledger(doc, "migrated", data={"from_status": old_status, "to_state": doc["state"]})
    _sync_sheet(doc, note=f"migrated from legacy state.json {now_iso()}")
    OUT.head(f"Migrated {episode_id}")
    OUT.bullet(f"legacy status: {old_status or '(none)'}")
    OUT.bullet(f"manifest state: {doc['state']}")
    OUT.dim(f"  python -m pipeline validate {episode_id}")
    return 0


# --------------------------------------------------------------------------
# Argument parsing
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m pipeline",
                                description="CurioPuff production pipeline")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str):
        return sub.add_parser(name, help=help_text)

    init = add("init", "create a manifest from a topic sheet row")
    init.add_argument("episode_id")
    init.add_argument("--project", help="studio project directory (relative to studio root)")
    init.set_defaults(func=cmd_init)

    preview = add("preview", "print the scene plan and cut sheet before rendering")
    preview.add_argument("episode_id")
    preview.add_argument("--studio-root", help="path to the AutoMake studio")
    preview.add_argument("--json", action="store_true")
    preview.set_defaults(func=cmd_preview)

    produce = add("produce", "render in the studio and validate artifacts")
    produce.add_argument("episode_id")
    produce.add_argument("--force", action="store_true", help="re-render even if a render exists")
    produce.add_argument("--dry-run", action="store_true", help="print the studio command only")
    produce.add_argument("--studio-root", help="path to the AutoMake studio")
    produce.add_argument("--json", action="store_true")
    produce.set_defaults(func=cmd_produce)

    validate = add("validate", "offline gate check, zero network calls")
    validate.add_argument("episode_id")
    validate.add_argument("--json", action="store_true")
    validate.add_argument("--skip-facts", action="store_true",
                          help="do not require accepted fact review")
    validate.set_defaults(func=cmd_validate)

    facts = add("facts", "show or accept the studio's fact review")
    facts.add_argument("episode_id")
    facts.add_argument("--accept", action="store_true")
    facts.add_argument("--reviewer", default="operator")
    facts.set_defaults(func=cmd_facts)

    review = add("review", "print the review package")
    review.add_argument("episode_id")
    review.set_defaults(func=cmd_review)

    approve = add("approve", "record an exact approval phrase")
    approve.add_argument("episode_id")
    approve.add_argument("--phrase", required=True)
    approve.add_argument("--platform", choices=("youtube", "instagram"))
    approve.add_argument("--reviewer", default="operator")
    approve.set_defaults(func=cmd_approve)

    reject = add("reject", "record REJECT or REVISE and void approvals")
    reject.add_argument("episode_id")
    reject.add_argument("--phrase", required=True, choices=("REJECT", "REVISE"))
    reject.add_argument("--reason", required=True)
    reject.set_defaults(func=cmd_reject)

    publish = add("publish", "upload after approval")
    publish.add_argument("episode_id")
    publish.add_argument("--platform", required=True, choices=("youtube", "instagram"))
    publish.add_argument("--dry-run", action="store_true", help="print the payload, no network")
    publish.add_argument("--confirm", help="pass PUBLISH to skip the interactive prompt")
    publish.add_argument("--force", action="store_true", help="re-publish a hash already published")
    publish.add_argument("--force-reason", help="why a duplicate publish is justified")
    publish.add_argument("--fresh-ig-container", action="store_true")
    publish.add_argument("--json", action="store_true")
    publish.set_defaults(func=cmd_publish)

    status = add("status", "where every episode stands")
    status.add_argument("episode_id", nargs="?")
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=cmd_status)

    led = add("ledger", "the append-only audit trail")
    led.add_argument("--episode")
    led.add_argument("--json", action="store_true")
    led.set_defaults(func=cmd_ledger)

    doc = add("doctor", "check the environment end to end")
    doc.add_argument("--json", action="store_true")
    doc.set_defaults(func=cmd_doctor)

    auth = add("auth", "one-time credential setup")
    auth.add_argument("provider", choices=("youtube",))
    auth.set_defaults(func=cmd_auth)

    migrate = add("migrate", "convert a legacy state.json into a manifest")
    migrate.add_argument("episode_id")
    migrate.add_argument("--project")
    migrate.set_defaults(func=cmd_migrate)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except GateBlocked as exc:
        return _fail(exc)
    except PipelineError as exc:
        return _fail(exc)
    except KeyboardInterrupt:
        print("\nInterrupted. Nothing was published.")
        return 130
