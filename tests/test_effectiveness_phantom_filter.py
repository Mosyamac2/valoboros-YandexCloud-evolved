"""Tests for phantom check ID filtering in EffectivenessTracker."""
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from ouroboros.validation.effectiveness import EffectivenessTracker


def _make_tracker(tmp_path: Path) -> EffectivenessTracker:
    return EffectivenessTracker(tmp_path)


def _write_findings(findings_path: Path, records: list[dict]) -> None:
    findings_path.parent.mkdir(parents=True, exist_ok=True)
    with open(findings_path, "w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")


REGISTERED_IDS = {"S8.CODE_SMELLS", "S2.DATA_PROFILING", "S4.TARGET_LEAKAGE"}

PHANTOM_IDS = {
    "S0.DATA_INTEGRITY",
    "S4.EAR_PREDICT_DUAL_ROLE",
    "S4.TEMPORAL_SPLIT_INTEGRITY",
    "S8.CODE_QUALITY",
}

ALL_IDS = REGISTERED_IDS | PHANTOM_IDS


def _make_records(check_id: str, bundle_id: str, verdict: str) -> dict:
    return {
        "check_id": check_id,
        "bundle_id": bundle_id,
        "verdict": verdict,
        "source": "self_assessed",
        "weight": 0.3,
        "timestamp": "2026-04-07T00:00:00+00:00",
        "finding_text": f"Test finding for {check_id}",
    }


class TestPhantomFilter:
    """Phantom check IDs should not pollute precision calculations."""

    def test_get_registered_check_ids_returns_none_gracefully(self, tmp_path):
        """When registry unavailable, returns None (no filter applied)."""
        tracker = _make_tracker(tmp_path)
        with patch.object(tracker, "_get_registered_check_ids", return_value=None):
            result = tracker._get_registered_check_ids()
        assert result is None

    def test_platform_metrics_excludes_phantom_ids(self, tmp_path):
        """Precision should only include registered check IDs."""
        tracker = _make_tracker(tmp_path)
        findings_path = tmp_path / "validations" / "validation_findings.jsonl"

        records = []
        # Real checks — all TPs
        for cid in REGISTERED_IDS:
            records.append(_make_records(cid, "bundle-001", "true_positive"))
        # Phantom checks — all FPs (dragging precision to 0)
        for cid in PHANTOM_IDS:
            records.append(_make_records(cid, "bundle-001", "false_positive"))

        _write_findings(findings_path, records)

        with patch.object(tracker, "_get_registered_check_ids", return_value=REGISTERED_IDS):
            metrics = tracker.get_platform_metrics()

        # All registered checks are TP → precision = 1.0
        assert metrics.mean_finding_precision == pytest.approx(1.0)

    def test_platform_metrics_no_filter_when_registry_unavailable(self, tmp_path):
        """When registry unavailable, all check IDs included (degraded mode)."""
        tracker = _make_tracker(tmp_path)
        findings_path = tmp_path / "validations" / "validation_findings.jsonl"

        records = [
            _make_records("S8.CODE_SMELLS", "bundle-001", "true_positive"),
            _make_records("S0.DATA_INTEGRITY", "bundle-001", "false_positive"),  # phantom FP
        ]
        _write_findings(findings_path, records)

        with patch.object(tracker, "_get_registered_check_ids", return_value=None):
            metrics = tracker.get_platform_metrics()

        # Both included → precision = 0.5 (one TP, one FP)
        assert metrics.mean_finding_precision == pytest.approx(0.5)

    def test_evolution_targets_excludes_phantom_ids(self, tmp_path):
        """Evolution targets should not include phantom check IDs even if precision=0."""
        tracker = _make_tracker(tmp_path)
        findings_path = tmp_path / "validations" / "validation_findings.jsonl"

        records = []
        # Phantom IDs with low precision (FPs)
        for cid in PHANTOM_IDS:
            records.append(_make_records(cid, "bundle-001", "false_positive"))
        # One real check with low precision too
        records.append(_make_records("S4.TARGET_LEAKAGE", "bundle-001", "false_positive"))

        _write_findings(findings_path, records)

        with patch.object(tracker, "_get_registered_check_ids", return_value=REGISTERED_IDS):
            targets = tracker.get_evolution_targets()

        target_ids = {t.description.split()[1] for t in targets}

        # No phantom IDs should appear
        for phantom_id in PHANTOM_IDS:
            assert phantom_id not in target_ids, f"Phantom ID {phantom_id} appeared in targets"

        # Real underperformer should appear
        assert "S4.TARGET_LEAKAGE" in target_ids

    def test_evolution_targets_empty_when_all_precision_ok(self, tmp_path):
        """No targets when all registered checks have acceptable precision."""
        tracker = _make_tracker(tmp_path)
        findings_path = tmp_path / "validations" / "validation_findings.jsonl"

        # All registered TPs
        records = [
            _make_records("S8.CODE_SMELLS", "bundle-001", "true_positive"),
            _make_records("S2.DATA_PROFILING", "bundle-001", "true_positive"),
        ]
        _write_findings(findings_path, records)

        with patch.object(tracker, "_get_registered_check_ids", return_value=REGISTERED_IDS):
            targets = tracker.get_evolution_targets()

        assert targets == []

    def test_precision_1_0_with_two_real_checks_only(self, tmp_path):
        """Mirrors the real-world state: S8.CODE_SMELLS + S2.DATA_PROFILING both TP."""
        tracker = _make_tracker(tmp_path)
        findings_path = tmp_path / "validations" / "validation_findings.jsonl"

        # Mirrors the actual findings.jsonl after Evolution #22
        records = [
            _make_records("S8.CODE_SMELLS", "bundle-001", "true_positive"),
            _make_records("S8.CODE_SMELLS", "bundle-002", "true_positive"),
            _make_records("S2.DATA_PROFILING", "bundle-001", "true_positive"),
            _make_records("S0.DATA_INTEGRITY", "bundle-old", "false_positive"),  # phantom
            _make_records("S4.EAR_PREDICT_DUAL_ROLE", "bundle-old", "false_positive"),  # phantom
        ]
        _write_findings(findings_path, records)

        with patch.object(tracker, "_get_registered_check_ids",
                          return_value={"S8.CODE_SMELLS", "S2.DATA_PROFILING"}):
            metrics = tracker.get_platform_metrics()

        assert metrics.mean_finding_precision == pytest.approx(1.0)
        assert metrics.total_bundles_with_feedback >= 2
