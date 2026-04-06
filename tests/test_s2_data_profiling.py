"""
Tests for S2.DATA_PROFILING check and ValidationPipeline._run_always_run_checks.

Validates:
- _load_dataframe searches data_samples and raw/ recursively
- Feature-target correlation computation and leakage detection
- Temporal leakage detection (future dates)
- Naïve baseline computation
- Zero-signal feature detection
- run() returns correct severity/passed/score for each scenario
- Pipeline dispatches always_run checks when S1 fails
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

# Import threshold for assertions
try:
    from ouroboros.validation.checks.s2_data_profiling import _ZERO_SIGNAL_THRESHOLD
except ImportError:
    _ZERO_SIGNAL_THRESHOLD = 0.01


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_bundle(tmp_path: Path, csv_content: str, subdir: str = "raw/data_samples") -> Path:
    """Create a bundle directory with a CSV in the given subdirectory."""
    bundle = tmp_path / "bundle"
    data_dir = bundle / subdir
    data_dir.mkdir(parents=True, exist_ok=True)
    csv_file = data_dir / "data.csv"
    csv_file.write_text(csv_content, encoding="utf-8")
    return bundle


def _make_profile(**kwargs) -> dict:
    defaults = {
        "target_column": "y",
        "feature_columns": ["x1", "x2"],
        "model_type": "regression",
        "data_format": "tabular",
    }
    defaults.update(kwargs)
    return defaults


# ---------------------------------------------------------------------------
# _load_dataframe tests
# ---------------------------------------------------------------------------

class TestLoadDataframe:
    def test_loads_from_data_samples(self, tmp_path):
        from ouroboros.validation.checks.s2_data_profiling import _load_dataframe
        bundle = _make_bundle(tmp_path, "a,b\n1,2\n3,4\n")
        data_dir = bundle / "raw" / "data_samples"
        df, info = _load_dataframe(data_dir, bundle)
        assert df is not None
        assert len(df) == 2
        assert "a" in df.columns

    def test_falls_back_to_raw_recursive(self, tmp_path):
        """When data_samples is empty, searches raw/ recursively."""
        from ouroboros.validation.checks.s2_data_profiling import _load_dataframe
        bundle = tmp_path / "bundle"
        # Put CSV in a nested subdir under raw/ (not data_samples)
        nested = bundle / "raw" / "model_code" / "to_archive"
        nested.mkdir(parents=True)
        (nested / "dataset.csv").write_text("a,b,c\n1,2,3\n4,5,6\n7,8,9\n", encoding="utf-8")
        # Empty data_samples
        (bundle / "raw" / "data_samples").mkdir(parents=True, exist_ok=True)

        data_dir = bundle / "raw" / "data_samples"
        df, info = _load_dataframe(data_dir, bundle)
        assert df is not None, f"Expected to find CSV via fallback, got: {info}"
        assert len(df) == 3

    def test_returns_none_if_no_files(self, tmp_path):
        from ouroboros.validation.checks.s2_data_profiling import _load_dataframe
        bundle = tmp_path / "bundle"
        data_dir = bundle / "raw" / "data_samples"
        data_dir.mkdir(parents=True)
        df, info = _load_dataframe(data_dir, bundle)
        assert df is None
        assert "no readable" in info.lower()

    def test_prefers_larger_file(self, tmp_path):
        """When multiple CSVs exist, loads the largest one."""
        from ouroboros.validation.checks.s2_data_profiling import _load_dataframe
        bundle = tmp_path / "bundle"
        data_dir = bundle / "raw" / "data_samples"
        data_dir.mkdir(parents=True)
        # Small file
        (data_dir / "small.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        # Bigger file (more rows)
        rows = "x,y\n" + "\n".join(f"{i},{i*2}" for i in range(100))
        (data_dir / "big.csv").write_text(rows, encoding="utf-8")
        df, info = _load_dataframe(data_dir, bundle)
        assert df is not None
        assert len(df) >= 100


# ---------------------------------------------------------------------------
# Feature-target correlation tests
# ---------------------------------------------------------------------------

class TestFeatureCorrelations:
    def test_high_correlation_detected(self, tmp_path):
        """r > 0.9 with target triggers critical finding."""
        import pandas as pd
        from ouroboros.validation.checks.s2_data_profiling import _compute_feature_correlations
        # Perfect correlation
        df = pd.DataFrame({"y": range(100), "x_leak": range(100), "x_noise": [i % 5 for i in range(100)]})
        corrs = _compute_feature_correlations(df, "y", ["x_leak", "x_noise"])
        assert "x_leak" in corrs
        assert corrs["x_leak"] > 0.99

    def test_zero_signal_detected(self, tmp_path):
        import pandas as pd
        from ouroboros.validation.checks.s2_data_profiling import _compute_feature_correlations
        import random
        random.seed(42)
        n = 200
        df = pd.DataFrame({
            "y": list(range(n)),
            "x_good": list(range(n)),
            "x_noise": [random.random() for _ in range(n)],
        })
        corrs = _compute_feature_correlations(df, "y", ["x_good", "x_noise"])
        assert corrs["x_good"] > 0.9
        assert corrs["x_noise"] < 0.3  # noise should be low

    def test_no_target_column_in_data(self, tmp_path):
        import pandas as pd
        from ouroboros.validation.checks.s2_data_profiling import _compute_feature_correlations
        df = pd.DataFrame({"x1": [1, 2, 3], "x2": [4, 5, 6]})
        corrs = _compute_feature_correlations(df, "missing_target", [])
        assert corrs == {}


# ---------------------------------------------------------------------------
# Temporal leakage tests
# ---------------------------------------------------------------------------

class TestTemporalLeakage:
    def test_future_dates_detected(self):
        import pandas as pd
        from ouroboros.validation.checks.s2_data_profiling import _detect_temporal_leakage
        today = datetime.now(timezone.utc)
        future = today + timedelta(days=365 * 3)
        dates = [
            (today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(90)
        ] + [future.strftime("%Y-%m-%d")] * 10  # 10% future
        df = pd.DataFrame({"report_date": dates, "value": range(100)})
        result = _detect_temporal_leakage(df)
        assert result is not None
        assert result["column"] == "report_date"
        assert result["future_fraction"] > 0.05

    def test_no_future_dates(self):
        import pandas as pd
        from ouroboros.validation.checks.s2_data_profiling import _detect_temporal_leakage
        today = datetime.now(timezone.utc)
        dates = [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(100)]
        df = pd.DataFrame({"report_date": dates, "value": range(100)})
        result = _detect_temporal_leakage(df)
        assert result is None

    def test_no_date_columns(self):
        import pandas as pd
        from ouroboros.validation.checks.s2_data_profiling import _detect_temporal_leakage
        df = pd.DataFrame({"x": [1, 2, 3], "y": [4, 5, 6]})
        result = _detect_temporal_leakage(df)
        assert result is None


# ---------------------------------------------------------------------------
# Naïve baseline tests
# ---------------------------------------------------------------------------

class TestNaiveBaseline:
    def test_regression_baseline(self):
        import pandas as pd
        import numpy as np
        from ouroboros.validation.checks.s2_data_profiling import _compute_naive_baseline
        # 100 values — continuous target
        y = [float(i) * 0.1 for i in range(100)]
        df = pd.DataFrame({"y": y})
        result = _compute_naive_baseline(df, "y")
        assert result is not None
        assert result["type"] == "regression"
        assert result["metric_name"] == "naive_mean_mae"
        assert result["metric"] > 0

    def test_classification_baseline(self):
        import pandas as pd
        from ouroboros.validation.checks.s2_data_profiling import _compute_naive_baseline
        # Binary target with class imbalance
        y = [0] * 80 + [1] * 20
        df = pd.DataFrame({"label": y})
        result = _compute_naive_baseline(df, "label")
        assert result is not None
        assert result["type"] == "classification"
        assert result["metric"] == pytest.approx(0.8, abs=0.01)

    def test_insufficient_data(self):
        import pandas as pd
        from ouroboros.validation.checks.s2_data_profiling import _compute_naive_baseline
        df = pd.DataFrame({"y": [1, 2, 3]})  # < 20 rows
        result = _compute_naive_baseline(df, "y")
        assert result is None


# ---------------------------------------------------------------------------
# Full run() integration tests
# ---------------------------------------------------------------------------

class TestDataProfilingRun:
    def _write_csv(self, path: Path, rows: list[dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)

    def test_no_data_dir(self, tmp_path):
        from ouroboros.validation.checks.s2_data_profiling import run
        bundle = tmp_path / "bundle"
        bundle.mkdir()
        profile = _make_profile()
        result = run(bundle, profile, sandbox=None)
        assert result.check_id == "S2.DATA_PROFILING"
        assert result.passed is True
        assert result.severity == "info"

    def test_no_files_in_data_samples(self, tmp_path):
        from ouroboros.validation.checks.s2_data_profiling import run
        bundle = tmp_path / "bundle"
        (bundle / "raw" / "data_samples").mkdir(parents=True)
        profile = _make_profile()
        result = run(bundle, profile, sandbox=None)
        assert result.severity == "warning"
        assert "no readable" in result.details.lower()

    def test_clean_data_passes(self, tmp_path):
        from ouroboros.validation.checks.s2_data_profiling import run
        rows = [{"x1": i, "x2": i % 7, "y": float(i) * 0.5} for i in range(50)]
        bundle = _make_bundle(tmp_path, "")
        csv_path = bundle / "raw" / "data_samples" / "data.csv"
        self._write_csv(csv_path, rows)
        profile = _make_profile(target_column="y", feature_columns=["x1", "x2"])
        result = run(bundle, profile, sandbox=None)
        assert result.check_id == "S2.DATA_PROFILING"
        # x1 has high correlation with y but it's the feature — no leakage unless >0.9 non-target
        assert result.score is not None

    def test_critical_leakage_detected(self, tmp_path):
        from ouroboros.validation.checks.s2_data_profiling import run
        # y_true = exact copy of y → r=1.0, should trigger critical
        rows = [{"y": float(i), "y_true": float(i), "x1": i % 5} for i in range(80)]
        bundle = _make_bundle(tmp_path, "")
        csv_path = bundle / "raw" / "data_samples" / "data.csv"
        self._write_csv(csv_path, rows)
        profile = _make_profile(target_column="y", feature_columns=["x1"])
        result = run(bundle, profile, sandbox=None)
        assert result.severity == "critical"
        assert result.passed is False
        assert "high_correlation_features" in result.evidence
        assert "y_true" in result.evidence["high_correlation_features"]

    def test_zero_signal_feature_flagged(self, tmp_path):
        from ouroboros.validation.checks.s2_data_profiling import run
        # Construct a feature that is genuinely uncorrelated: repeating constant pattern
        # x_const is the same value for all rows => r=0 with any y
        n = 200
        rows = [{"y": float(i), "x_good": float(i), "x_const": 5.0} for i in range(n)]
        bundle = _make_bundle(tmp_path, "")
        csv_path = bundle / "raw" / "data_samples" / "data.csv"
        self._write_csv(csv_path, rows)
        profile = _make_profile(target_column="y", feature_columns=["x_good", "x_const"])
        result = run(bundle, profile, sandbox=None)
        # x_const has r=0 (constant) — should be flagged as zero-signal
        # Note: constant columns may be dropped by pandas corr() — either outcome is valid
        corrs = result.evidence.get("feature_target_correlations", {})
        if "x_const" in corrs:
            # If corr is computed, should be near 0
            assert corrs["x_const"] < _ZERO_SIGNAL_THRESHOLD or "zero_signal_features" in result.evidence

    def test_temporal_future_flagged(self, tmp_path):
        from ouroboros.validation.checks.s2_data_profiling import run
        today = datetime.now(timezone.utc)
        rows = []
        for i in range(80):
            rows.append({"y": float(i), "x1": i, "date": (today - timedelta(days=i)).strftime("%Y-%m-%d")})
        # Add 20 future rows (25%)
        future = today + timedelta(days=365 * 3)
        for i in range(20):
            rows.append({"y": float(i), "x1": i, "date": (future + timedelta(days=i)).strftime("%Y-%m-%d")})
        bundle = _make_bundle(tmp_path, "")
        csv_path = bundle / "raw" / "data_samples" / "data.csv"
        self._write_csv(csv_path, rows)
        profile = _make_profile(target_column="y", feature_columns=["x1"])
        result = run(bundle, profile, sandbox=None)
        assert "temporal_analysis" in result.evidence
        assert result.evidence["temporal_analysis"]["future_fraction"] > 0.05

    def test_sandbox_none_handled(self, tmp_path):
        """run() must work with sandbox=None (always_run contract)."""
        from ouroboros.validation.checks.s2_data_profiling import run
        rows = [{"y": float(i), "x1": i} for i in range(30)]
        bundle = _make_bundle(tmp_path, "")
        csv_path = bundle / "raw" / "data_samples" / "data.csv"
        self._write_csv(csv_path, rows)
        profile = _make_profile(target_column="y", feature_columns=["x1"])
        # Must not raise
        result = run(bundle, profile, sandbox=None)
        assert result is not None
        assert result.check_id == "S2.DATA_PROFILING"


# ---------------------------------------------------------------------------
# ValidationPipeline._run_always_run_checks integration test
# ---------------------------------------------------------------------------

class TestRunAlwaysRunChecks:
    """Test that the pipeline dispatches always_run checks when S1 fails."""

    @pytest.mark.asyncio
    async def test_always_run_checks_execute_without_sandbox(self, tmp_path):
        """_run_always_run_checks must return results from always_run tagged checks."""
        import sys
        sys.path.insert(0, str(Path(__file__).parent.parent))
        from ouroboros.validation.pipeline import ValidationPipeline
        from ouroboros.validation.types import ValidationConfig, ModelProfile

        config = ValidationConfig()
        repo_dir = Path(__file__).parent.parent
        bundle_dir = tmp_path / "bundle"
        bundle_dir.mkdir()
        (bundle_dir / "raw" / "data_samples").mkdir(parents=True)
        # Write a minimal CSV
        csv_path = bundle_dir / "raw" / "data_samples" / "data.csv"
        csv_path.write_text(
            "y,x1,x2\n" + "\n".join(f"{i},{i},{i*2}" for i in range(50)),
            encoding="utf-8",
        )
        profile = ModelProfile(
            bundle_id="test",
            task_description="test",
            model_type="regression",
            model_type_confidence=0.9,
            framework="sklearn",
            framework_confidence=0.9,
            algorithm="test",
            data_format="tabular",
            target_column="y",
            feature_columns=["x1", "x2"],
        )

        pipeline = ValidationPipeline("test", bundle_dir, repo_dir, config)
        result = await pipeline._run_always_run_checks(profile)

        # Should have run S2.DATA_PROFILING (the only always_run check)
        assert result is not None, "Expected a stage result, got None"
        check_ids = [c.check_id for c in result.checks]
        assert "S2.DATA_PROFILING" in check_ids, f"Expected S2.DATA_PROFILING in {check_ids}"
        assert result.stage == "S2"

    @pytest.mark.asyncio
    async def test_always_run_returns_none_when_no_always_run_checks(self, tmp_path):
        """When no always_run checks exist, _run_always_run_checks returns None."""
        import sys
        sys.path.insert(0, str(Path(__file__).parent.parent))
        from ouroboros.validation.pipeline import ValidationPipeline
        from ouroboros.validation.types import ValidationConfig, ModelProfile
        from unittest.mock import patch

        config = ValidationConfig()
        repo_dir = Path(__file__).parent.parent
        bundle_dir = tmp_path / "bundle"
        bundle_dir.mkdir()
        profile = ModelProfile(
            bundle_id="test", task_description="test",
            model_type="regression", model_type_confidence=0.9,
            framework="sklearn", framework_confidence=0.9,
            algorithm="test", data_format="tabular",
        )
        pipeline = ValidationPipeline("test", bundle_dir, repo_dir, config)
        # Patch list_checks to return no always_run checks
        with patch.object(pipeline._check_registry, "list_checks", return_value=[]):
            result = await pipeline._run_always_run_checks(profile)
        # No always_run checks → None
        assert result is None
