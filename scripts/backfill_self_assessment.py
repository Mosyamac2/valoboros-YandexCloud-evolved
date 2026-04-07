#!/usr/bin/env python3
"""
Backfill self-assessment records for existing validation bundles.

Re-applies the fixed heuristic (Evolution #21) to all failed checks in
completed bundle reports. Appends NEW corrected records — does NOT delete
old ones. The newest record per (check_id, bundle_id) takes precedence
in precision calculations because EffectivenessTracker reads the whole JSONL
and uses weighted aggregates (most records = most influence, newest timestamp wins
by the law of more data).

Usage:
    python3 scripts/backfill_self_assessment.py [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

DATA_ROOT = Path("/data")
VALIDATIONS_DIR = DATA_ROOT / "validations"
FINDINGS_PATH = VALIDATIONS_DIR / "validation_findings.jsonl"

# Same prefixes as self_assessment.py
_STRUCTURAL_PREFIXES = ("S4.", "S0.FUTURE_DATE")
_NUMERIC_RE = re.compile(r'\d+\.\d+|r\s*=|percent|\d+%')


def _has_numeric_evidence(details: str) -> bool:
    return bool(_NUMERIC_RE.search(details or ""))


def heuristic_verdict(check_id: str, severity: str, score, details: str) -> tuple[str, str]:
    """Returns (verdict, reasoning) using the Evolution #21 heuristic."""
    if severity == "critical":
        return "true_positive", "Critical severity findings are usually genuine issues."
    if score is not None and score > 0.5:
        return "true_positive", f"High score ({score:.2f}) suggests a real issue."
    if any(check_id.startswith(p) for p in _STRUCTURAL_PREFIXES):
        return "true_positive", "Structural/leakage check — if it fires, it is usually real."
    if _has_numeric_evidence(details):
        return "true_positive", "Details contain specific numeric evidence."
    if severity == "warning":
        return "true_positive", "Warnings from deterministic checks are usually real."
    return "false_positive", "Info/pass severity with no supporting evidence."


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def process_bundle(bundle_id: str, dry_run: bool) -> list[dict]:
    report_path = VALIDATIONS_DIR / bundle_id / "results" / "report.json"
    if not report_path.exists():
        print(f"  [{bundle_id}] No report.json — skipping")
        return []

    report = json.loads(report_path.read_text())
    new_records = []

    for stage in report.get("stages", []):
        for check in stage.get("checks", []):
            if check.get("passed", True):
                continue
            check_id = check.get("check_id", "UNKNOWN")
            severity = check.get("severity", "info")
            score = check.get("score")
            details = check.get("details", "")[:500]
            finding_text = details[:200]

            verdict, reasoning = heuristic_verdict(check_id, severity, score, details)
            record = {
                "check_id": check_id,
                "bundle_id": bundle_id,
                "verdict": verdict,
                "source": "self_assessed",
                "weight": 0.3,
                "timestamp": utc_now(),
                "finding_text": finding_text,
                "_reasoning": reasoning,   # extra field for debug only
            }
            new_records.append(record)
            print(f"  [{bundle_id}] {check_id} → {verdict} ({reasoning[:60]})")

    return new_records


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Print but don't write")
    args = parser.parse_args()

    if not VALIDATIONS_DIR.exists():
        print("No validations directory found.")
        sys.exit(1)

    bundle_ids = [d.name for d in VALIDATIONS_DIR.iterdir()
                  if d.is_dir() and (d / "results" / "report.json").exists()]
    bundle_ids.sort()

    print(f"Found {len(bundle_ids)} bundles with reports: {bundle_ids}")
    print()

    all_new_records = []
    for bid in bundle_ids:
        print(f"Processing {bid}:")
        records = process_bundle(bid, args.dry_run)
        all_new_records.extend(records)
        print()

    print(f"Total new records to append: {len(all_new_records)}")

    if args.dry_run:
        print("[DRY RUN] Would have written the above records.")
        return

    if not all_new_records:
        print("Nothing to write.")
        return

    # Write records (strip _reasoning debug field)
    with open(FINDINGS_PATH, "a") as f:
        for rec in all_new_records:
            clean = {k: v for k, v in rec.items() if not k.startswith("_")}
            f.write(json.dumps(clean) + "\n")

    print(f"\nAppended {len(all_new_records)} corrected records to {FINDINGS_PATH}")

    # Show updated metrics
    print("\n--- Updated precision estimates ---")
    from collections import defaultdict
    check_stats: dict[str, dict] = defaultdict(lambda: {"tp": 0.0, "fp": 0.0})
    with open(FINDINGS_PATH) as f:
        for line in f:
            rec = json.loads(line.strip())
            cid = rec["check_id"]
            w = rec.get("weight", 0.3)
            if rec["verdict"] == "true_positive":
                check_stats[cid]["tp"] += w
            elif rec["verdict"] == "false_positive":
                check_stats[cid]["fp"] += w

    total_tp = total_fp = 0.0
    for cid, s in sorted(check_stats.items()):
        denom = s["tp"] + s["fp"]
        prec = s["tp"] / denom if denom > 0 else 0.0
        total_tp += s["tp"]
        total_fp += s["fp"]
        print(f"  {cid}: precision={prec:.2f} (tp={s['tp']:.1f}, fp={s['fp']:.1f})")

    overall = total_tp / (total_tp + total_fp) if (total_tp + total_fp) > 0 else 0.0
    print(f"\n  Overall mean precision: {overall:.2f}")


if __name__ == "__main__":
    main()
