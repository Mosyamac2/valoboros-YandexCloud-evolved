"""
Ouroboros validation platform — Tier 0 self-assessment.

After every validation, the LLM reviews its own findings and rates each
as likely-TP or likely-FP.  Stored with source="self_assessed", weight=0.3.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from ouroboros.validation.effectiveness import EffectivenessTracker
from ouroboros.validation.types import CheckResult, ValidationConfig, ValidationReport

log = logging.getLogger(__name__)

_SELF_ASSESS_PROMPT = """\
You previously validated an ML model and produced findings. Now review each finding
and assess whether it is likely a true positive or false positive.

For each finding below, respond with a JSON object:
{{"check_id": "<id>", "verdict": "likely_tp" or "likely_fp", "reasoning": "<brief explanation>"}}

Return a JSON array of these objects.

## Findings to assess
{findings}
"""


async def run_self_assessment(
    bundle_dir: Path,
    report: ValidationReport,
    config: ValidationConfig,
    tracker: EffectivenessTracker,
) -> list[dict[str, Any]]:
    """Run Tier 0 self-assessment on all failed findings in the report."""
    failed_checks: list[CheckResult] = []
    for stage in report.stages:
        for check in stage.checks:
            if not check.passed:
                failed_checks.append(check)

    if not failed_checks:
        return []

    # Try LLM assessment
    try:
        assessments = await _call_llm_assessment(failed_checks, config)
    except Exception as exc:
        log.warning("LLM self-assessment failed, using heuristic: %s", exc)
        assessments = _heuristic_assessment(failed_checks)

    # Build check_id → details lookup for finding_text
    details_by_id: dict[str, str] = {}
    for stage in report.stages:
        for check in stage.checks:
            if not check.passed:
                details_by_id[check.check_id] = (check.details or "")[:500]

    # Record in effectiveness tracker
    for a in assessments:
        tracker.record_self_assessment(
            check_id=a["check_id"],
            bundle_id=report.bundle_id,
            likely_verdict=a["verdict"],
            reasoning=a.get("reasoning", ""),
            finding_text=details_by_id.get(a["check_id"], ""),
        )

    return assessments


async def _call_llm_assessment(
    failed_checks: list[CheckResult],
    config: ValidationConfig,
) -> list[dict[str, Any]]:
    from ouroboros.llm import LLMClient

    findings_text = "\n".join(
        f"- [{c.check_id}] severity={c.severity}, details: {c.details[:200]}"
        for c in failed_checks
    )
    prompt = _SELF_ASSESS_PROMPT.format(findings=findings_text)

    client = LLMClient()
    response, _usage = await asyncio.to_thread(
        client.chat,
        messages=[
            {"role": "system", "content": "You assess ML validation findings. Return only JSON."},
            {"role": "user", "content": prompt},
        ],
        model=config.comprehension_model,
        reasoning_effort="low",
        max_tokens=4096,
    )

    text = response.get("content", "")
    if isinstance(text, list):
        text = " ".join(b.get("text", "") for b in text if isinstance(b, dict))
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
    if text.endswith("```"):
        text = text.rsplit("```", 1)[0]

    return json.loads(text.strip())


_STRUCTURAL_PREFIXES = ("S4.", "S0.FUTURE_DATE")
_NUMERIC_EVIDENCE_RE = None


def _has_numeric_evidence(details: str) -> bool:
    """Check if details contain specific numeric evidence (numbers, percentages, r=)."""
    import re
    global _NUMERIC_EVIDENCE_RE
    if _NUMERIC_EVIDENCE_RE is None:
        _NUMERIC_EVIDENCE_RE = re.compile(r'\d+\.\d+|r\s*=|percent|\d+%')
    return bool(_NUMERIC_EVIDENCE_RE.search(details or ""))


def _heuristic_assessment(failed_checks: list[CheckResult]) -> list[dict[str, Any]]:
    """Heuristic when LLM is unavailable. Deterministic checks that fire are usually real."""
    results = []
    for c in failed_checks:
        details = c.details or ""
        if c.severity == "critical":
            verdict = "likely_tp"
            reasoning = "Critical severity findings are usually genuine issues."
        elif c.score is not None and c.score > 0.5:
            verdict = "likely_tp"
            reasoning = f"High score ({c.score:.2f}) suggests a real issue."
        elif any(c.check_id.startswith(p) for p in _STRUCTURAL_PREFIXES):
            verdict = "likely_tp"
            reasoning = "Structural/leakage check — if it fires, it is usually real."
        elif _has_numeric_evidence(details):
            verdict = "likely_tp"
            reasoning = "Details contain specific numeric evidence."
        elif c.severity == "warning":
            verdict = "likely_tp"
            reasoning = "Warnings from deterministic checks are usually real."
        else:
            # info/pass severity with no other signal
            verdict = "likely_fp"
            reasoning = "Info/pass severity with no supporting evidence."
        results.append({
            "check_id": c.check_id,
            "verdict": verdict,
            "reasoning": reasoning,
        })
    return results
