"""Voice release policy.

`AutoMake/docs/voice_release_decision.md` records the studio's own decision:
Edge-TTS `en-US-JennyNeural` is `approved_for_publish: false`,
`upload_status: blocked`, commercial use `under_review`, risk **HIGH**. This
module turns that prose into an enforced gate so an Edge-TTS render can never
reach `approve`.

The policy itself lives in `brand/voice_policy.json` so it is reviewable and
versioned rather than buried in code. Anything not explicitly allowed is
blocked — fail closed, because the cost of guessing wrong here is a licence
problem on a published video.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .core import BRAND_DIR, PipelineError, load_json, sha256_json

POLICY_PATH = BRAND_DIR / "voice_policy.json"

#: Files the studio writes about narration, most specific first.
VOICE_LOG = Path("data/voice_generation_log.json")
SCRIPT_JSON = Path("script.json")


def load_policy(path: Path | None = None) -> dict[str, Any]:
    p = path or POLICY_PATH
    if not p.exists():
        raise PipelineError(
            f"Voice policy not found at {p}.",
            hint="Restore brand/voice_policy.json; the gate will not guess.",
        )
    policy = load_json(p, {}) or {}
    for key in ("allowed_engines", "blocked_engines"):
        if not isinstance(policy.get(key), list):
            raise PipelineError(f"{p.name} is missing the {key!r} list.")
    return policy


# --------------------------------------------------------------------------
# Reading what the studio actually used
# --------------------------------------------------------------------------

def project_dir(manifest: dict[str, Any]) -> Path | None:
    """Where the studio wrote this episode, if the manifest says.

    The voice record lives beside the render, so the gate has to know which
    project produced the video. Without that link the narration cannot be
    audited, and the gate blocks rather than assuming.
    """
    studio = manifest.get("studio") or {}
    root, project = studio.get("root"), studio.get("project")
    if not root or not project:
        return None
    return Path(root) / project


def read(project_dir: Path) -> dict[str, Any] | None:
    """Return the narration engine/voice the studio recorded, or None.

    ``data/voice_generation_log.json`` is authoritative when present; the
    compiled ``script.json`` is the fallback. Neither is invented: if both are
    absent, the caller must block rather than assume.
    """
    log = project_dir / VOICE_LOG
    if log.exists():
        data = load_json(log, {}) or {}
        record = {
            "engine": _norm(data.get("engine") or data.get("provider")),
            "model": data.get("model"),
            "voice": data.get("voice"),
            "license": _norm(data.get("license")),
            "source": str(log),
        }
        record["sha256"] = sha256_json({k: v for k, v in record.items() if k != "sha256"})
        return record

    script = project_dir / SCRIPT_JSON
    if script.exists():
        data = load_json(script, {}) or {}
        engine = _norm(data.get("tts_provider") or data.get("voice_provider"))
        if not engine:
            return None
        record = {
            "engine": engine,
            "model": data.get("fish_model"),
            "voice": data.get("voice"),
            "license": _norm(data.get("voice_license") or data.get("license")),
            "source": str(script),
            "note": "read from script.json — the studio wrote no voice_generation_log.json",
        }
        record["sha256"] = sha256_json({k: v for k, v in record.items() if k != "sha256"})
        return record
    return None


def _norm(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    return text or None


# --------------------------------------------------------------------------
# Assessment
# --------------------------------------------------------------------------

def assess(record: dict[str, Any] | None, policy: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return ``{ok, blocking, warnings, engine, voice, license}``."""
    policy = policy or load_policy()
    blocking: list[str] = []
    warnings: list[str] = []

    if not record:
        return {
            "ok": False,
            "engine": None,
            "voice": None,
            "license": None,
            "blocking": ["no voice record: the studio did not record which engine "
                         "or voice produced the narration"],
            "warnings": [],
        }

    engine = _norm(record.get("engine")) or ""
    voice = _norm(record.get("voice")) or ""
    license_ = _norm(record.get("license")) or ""

    allowed = {e.lower() for e in policy["allowed_engines"]}
    blocked_engines = {e.lower() for e in policy["blocked_engines"]}
    blocked_licenses = {x.lower() for x in policy.get("blocked_licenses", [])}
    blocked_patterns = [p.lower() for p in policy.get("blocked_voice_patterns", [])]

    if not engine:
        blocking.append("voice record has no engine")
    elif engine in blocked_engines:
        blocking.append(
            f"engine {engine!r} is blocked by brand/voice_policy.json "
            "(Edge-TTS is approved_for_publish=false, upload_status=blocked)"
        )
    elif engine not in allowed:
        blocking.append(
            f"engine {engine!r} is not on the approved list "
            f"({', '.join(sorted(allowed))})"
        )

    for pattern in blocked_patterns:
        if pattern in voice:
            blocking.append(f"voice {voice!r} matches blocked pattern {pattern!r}")

    if license_ in blocked_licenses:
        blocking.append(
            f"licence {license_!r} is not cleared for publishing"
        )
    elif not license_:
        warnings.append(
            "no licence recorded for this voice; the studio's voice policy "
            "does not document it — record it before monetizing"
        )

    return {
        "ok": not blocking,
        "engine": engine or None,
        "voice": voice or None,
        "license": license_ or None,
        "model": record.get("model"),
        "source": record.get("source"),
        "blocking": blocking,
        "warnings": warnings,
    }


def summary(report: dict[str, Any]) -> str:
    if not report["ok"]:
        return "; ".join(report["blocking"])
    engine = report.get("engine") or "?"
    voice = report.get("voice") or "?"
    license_ = report.get("license") or "licence not recorded"
    return f"{engine} / {voice} ({license_})"


# --------------------------------------------------------------------------
# Externally rendered narration (declared, not audited)
# --------------------------------------------------------------------------

#: The complete set of fields an external renderer must declare. This is the
#: contract in ``docs/ARENA-HANDOFF.md``. Nothing else is inferred: a package
#: that does not state these three facts cannot be assessed, and the gate
#: blocks rather than assuming a narrator.
DECLARED_FIELDS = ("engine", "voice", "license")


def read_declared(path: Path) -> dict[str, Any]:
    """Read ``narration_provenance.json`` from an ingested package.

    Accepted shapes, both explicit and documented::

        {"engine": "kokoro", "voice": "am_michael", "license": "apache-2.0"}
        {"voice": {"engine": "kokoro", "voice": "am_michael", "license": "apache-2.0"}}

    A file that does not declare all three fails closed and names the fields
    it *did* find, so the operator can fix the producer instead of guessing.
    """
    if not path.exists():
        raise PipelineError(
            f"Narration provenance not found at {path}.",
            hint="Ingest the package again; do not hand-write provenance.",
        )
    data = load_json(path, {}) or {}
    if not isinstance(data, dict):
        raise PipelineError(f"{path.name} is not a JSON object.")
    nested = data.get("voice")
    block = nested if isinstance(nested, dict) else data
    missing = [f for f in DECLARED_FIELDS if not str(block.get(f) or "").strip()]
    if missing:
        raise PipelineError(
            f"{path.name} does not declare {', '.join(missing)}.",
            hint="Observed top-level keys: "
                 + (", ".join(sorted(data.keys())) or "(none)")
                 + ". Provenance is never inferred.",
        )
    record = {
        "engine": _norm(block.get("engine")),
        "model": block.get("model"),
        "voice": block.get("voice"),
        "license": _norm(block.get("license")),
        "source": str(path),
        "provenance": "declared",
    }
    record["sha256"] = sha256_json({k: v for k, v in record.items() if k != "sha256"})
    return record
