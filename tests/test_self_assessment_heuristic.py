"""Tests for the improved self-assessment heuristic and finding_text storage."""

from __future__ import annotations

import pytest
from pathlib import Path
from ouroboros.validation.types import CheckResult
from ouroboros.validation.self_assessment import _heuristic_assessment, _has_numeric_evidence


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _check(check_id: str, severity: str, details: str, score=None) -> CheckResult:
    return CheckResult(
        check_id=check_id, check_name=check_id,
        severity=severity, passed=False, score=score,
        details=details, evidence={},
        methodology_version="seed", improvement_suggestion=None,
    )


# ---------------------------------------------------------------------------
# _has_numeric_evidence
# ---------------------------------------------------------------------------

class TestNumericEvidence:
    def test_detects_decimal(self):
        assert _has_numeric_evidence("Score is 0.94 correlation") is True

    def test_detects_r_equals(self):
        assert _has_numeric_evidence("Feature r=0.001 near zero") is True

    def test_detects_percent(self):
        assert _has_numeric_evidence("90.4% of rows exceed threshold") is True

    def test_detects_percent_symbol(self):
        assert _has_numeric_evidence("Found 41% missing") is True

    def test_no_evidence(self):
        assert _has_numeric_evidence("No visible train/test split found") is False

    def test_empty(self):
        assert _has_numeric_evidence("") is False

    def test_none(self):
        assert _has_numeric_evidence(None) is False  # type: ignore


# ---------------------------------------------------------------------------
# _heuristic_assessment
# ---------------------------------------------------------------------------

class TestHeuristicAssessment:

    def test_critical_is_tp(self):
        checks = [_check("S8.CODE_SMELLS", "critical", "Cell order bug: uses features before defined")]
        results = _heuristic_assessment(checks)
        assert results[0]["verdict"] == "likely_tp"

    def test_high_score_is_tp(self):
        checks = [_check("S3.TRAIN_TEST_GAP", "warning", "Gap detected", score=0.85)]
        results = _heuristic_assessment(checks)
        assert results[0]["verdict"] == "likely_tp"

    def test_structural_leakage_s4_is_tp(self):
        """S4.* checks fire on real leakage — should always be TP."""
        checks = [_check("S4.TARGET_LEAKAGE", "warning", "High correlation detected")]
        results = _heuristic_assessment(checks)
        assert results[0]["verdict"] == "likely_tp"

    def test_future_date_is_tp(self):
        """S0.FUTURE_DATE_LEAK is a structural check — real if it fires."""
        checks = [_check("S0.FUTURE_DATE_LEAK", "warning", "Test set has dates to 2029")]
        results = _heuristic_assessment(checks)
        assert results[0]["verdict"] == "likely_tp"

    def test_ear_dual_role_is_tp(self):
        """S4.EAR_PREDICT_DUAL_ROLE is an S4 structural check."""
        checks = [_check("S4.EAR_PREDICT_DUAL_ROLE", "warning", "Circular dependency found")]
        results = _heuristic_assessment(checks)
        assert results[0]["verdict"] == "likely_tp"

    def test_numeric_evidence_is_tp(self):
        """Details with r=0.94 constitute evidence — should be TP."""
        checks = [_check("S0.DATA_INTEGRITY", "warning", "addr1 has r=0.001 near-zero correlation")]
        results = _heuristic_assessment(checks)
        assert results[0]["verdict"] == "likely_tp"

    def test_warning_without_evidence_is_tp(self):
        """Warnings from deterministic checks are real by default."""
        checks = [_check("S8.CODE_QUALITY", "warning", "No random seed set")]
        results = _heuristic_assessment(checks)
        assert results[0]["verdict"] == "likely_tp"

    def test_info_severity_is_fp(self):
        checks = [_check("S2.SOMETHING", "info", "Informational note only")]
        results = _heuristic_assessment(checks)
        assert results[0]["verdict"] == "likely_fp"

    def test_reasoning_always_present(self):
        checks = [
            _check("S8.CODE_SMELLS", "critical", "Cell order bug"),
            _check("S2.INFO", "info", "Just info"),
        ]
        results = _heuristic_assessment(checks)
        for r in results:
            assert "reasoning" in r
            assert len(r["reasoning"]) > 5

    def test_preserves_check_id(self):
        checks = [_check("S4.SOMETHING", "warning", "Some finding")]
        results = _heuristic_assessment(checks)
        assert results[0]["check_id"] == "S4.SOMETHING"

    def test_multiple_checks_all_assessed(self):
        """All checks must appear in output exactly once."""
        checks = [
            _check("S0.FUTURE_DATE_LEAK", "warning", "Future dates 2029"),
            _check("S4.LEAKAGE", "warning", "r=0.94 correlation"),
            _check("S8.CODE_SMELLS", "critical", "Cell ordering"),
            _check("S2.INFO", "info", "Low-signal info"),
        ]
        results = _heuristic_assessment(checks)
        assert len(results) == 4
        ids = [r["check_id"] for r in results]
        assert "S0.FUTURE_DATE_LEAK" in ids
        assert "S4.LEAKAGE" in ids
        assert "S8.CODE_SMELLS" in ids
        assert "S2.INFO" in ids


# ---------------------------------------------------------------------------
# EffectivenessTracker.record_self_assessment finding_text storage
# ---------------------------------------------------------------------------

class TestFindingTextStorage:
    def test_finding_text_stored(self, tmp_path):
        from ouroboros.validation.effectiveness import EffectivenessTracker
        import json

        tracker = EffectivenessTracker(data_root=tmp_path)
        tracker.record_self_assessment(
            check_id="S4.TARGET_LEAKAGE",
            bundle_id="test-bundle-001",
            likely_verdict="likely_tp",
            reasoning="Structural check",
            finding_text="r=0.94 correlation between EAR_y_true and target",
        )

        records = list(tracker._findings_path.open())
        assert len(records) == 1
        stored = json.loads(records[0])
        assert stored["check_id"] == "S4.TARGET_LEAKAGE"
        assert stored["verdict"] == "true_positive"
        assert "r=0.94" in stored["finding_text"]

    def test_finding_text_defaults_empty(self, tmp_path):
        from ouroboros.validation.effectiveness import EffectivenessTracker
        import json

        tracker = EffectivenessTracker(data_root=tmp_path)
        tracker.record_self_assessment(
            check_id="S8.CODE_SMELLS",
            bundle_id="test-bundle-002",
            likely_verdict="likely_tp",
            reasoning="Critical",
        )

        records = list(tracker._findings_path.open())
        stored = json.loads(records[0])
        assert stored["finding_text"] == ""
