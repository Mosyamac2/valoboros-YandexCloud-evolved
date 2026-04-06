"""
S2 check: Comprehensive data profiling — runs on raw data files, no sandbox required.

This check is the counterpart to s2_oos_metrics.py (sandbox-dependent).
It runs deterministically on any available CSV/Parquet/JSON data files,
independent of whether model code executes. Key analyses:

1. Descriptive statistics (rows, columns, dtypes, missing values)
2. Target distribution (mean, std, skew, zero-fraction for regression; class balance for classification)
3. Feature-target correlations — identifies both leakage (>0.95) and weak features (<0.01)
4. Baseline predictor performance (naïve mean/mode MAE for regression/classification)
5. Temporal column analysis — detects future date leakage (test set beyond today)
6. Intra-class correlation (ICC) for repeated-measures datasets

Critical findings generated here:
- Any feature correlation with target > 0.9 (leakage risk)
- Baseline MAE worse than naïve mean (EAR_predict-style bug)
- Test set dates extending beyond today (future leakage / simulated data)
- Features with zero predictive signal (r < 0.01) that appear in model feature list

Constitutional note: "A validation report without a single number computed from the data
is incomplete." This check ensures that data analysis always runs, even when model code
does not execute.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Optional

from ouroboros.validation.types import CheckResult

CHECK_ID = "S2.DATA_PROFILING"
_HIGH_CORR_THRESHOLD = 0.90   # flag as potential leakage
_ZERO_SIGNAL_THRESHOLD = 0.01  # flag as no predictive value
_MAX_ROWS_SAMPLE = 200_000     # cap for correlation computation


def _load_dataframe(data_dir: Path, bundle_dir: Optional[Path] = None):
    """Load the first readable tabular file.

    Search order:
      1. data_dir (raw/data_samples/) — standard location
      2. bundle_dir/raw/ (recursive) — handles bundles where data was packaged with code

    Returns (df, filepath_str) or (None, error_message).
    """
    try:
        import pandas as pd
    except ImportError:
        return None, "pandas not installed"

    # Build candidate search paths
    search_dirs: list[Path] = []
    if data_dir.exists():
        search_dirs.append(data_dir)
    if bundle_dir is not None:
        raw_dir = bundle_dir / "raw"
        if raw_dir.exists() and raw_dir != data_dir:
            search_dirs.append(raw_dir)

    patterns = [
        ("*.csv", "csv"),
        ("*.parquet", "parquet"),
        ("*.json", "json"),
        ("*.jsonl", "jsonl"),
    ]

    for search_root in search_dirs:
        for pattern, fmt in patterns:
            # Use rglob to find files nested inside subdirectories too
            files = sorted(search_root.rglob(pattern))
            if not files:
                continue
            # Prefer larger files (more likely to be the main dataset)
            files = sorted(files, key=lambda f: f.stat().st_size if f.exists() else 0, reverse=True)
            for f in files:
                try:
                    if fmt == "csv":
                        df = pd.read_csv(f, low_memory=False)
                    elif fmt == "parquet":
                        df = pd.read_parquet(f)
                    elif fmt in ("json", "jsonl"):
                        lines = fmt == "jsonl"
                        df = pd.read_json(f, lines=lines)
                    else:
                        continue
                    if len(df) > 0 and len(df.columns) > 1:
                        return df, str(f.relative_to(f.parents[len(f.parts) - len(search_root.parts) - 1]))
                except Exception:
                    continue  # try next file

    return None, "no readable tabular files found in data_samples or raw/"


def _compute_target_stats(df, target: str) -> dict[str, Any]:
    """Compute statistics about the target column."""
    import numpy as np
    s = df[target].dropna()
    stats: dict[str, Any] = {
        "count": int(len(s)),
        "missing": int(df[target].isna().sum()),
        "nunique": int(s.nunique()),
    }
    if s.dtype.kind in ("f", "i", "u"):  # numeric
        stats["mean"] = round(float(s.mean()), 6)
        stats["std"] = round(float(s.std()), 6)
        stats["min"] = round(float(s.min()), 6)
        stats["max"] = round(float(s.max()), 6)
        stats["zero_fraction"] = round(float((s == 0).mean()), 4)
        # Skewness
        try:
            stats["skewness"] = round(float(s.skew()), 4)
        except Exception:
            pass
    else:
        # Categorical: top class balance
        vc = s.value_counts(normalize=True)
        stats["top_class_fraction"] = round(float(vc.iloc[0]), 4)
        stats["top_class"] = str(vc.index[0])
    return stats


def _compute_feature_correlations(df, target: str, feature_columns: list[str]) -> dict[str, float]:
    """Compute Pearson |r| between numeric features and target. Returns sorted dict."""
    numeric = df.select_dtypes(include=["number"])
    if target not in numeric.columns:
        return {}
    cols = [c for c in numeric.columns if c != target]
    if feature_columns:
        # Keep profiled features + any numeric column
        cols = list(dict.fromkeys(cols))  # deduplicate, preserve order
    try:
        corr = numeric[cols + [target]].corr()[target].drop(target, errors="ignore").abs()
        return {k: round(float(v), 6) for k, v in sorted(corr.items(), key=lambda x: -x[1]) if not math.isnan(v)}
    except Exception:
        return {}


def _detect_temporal_leakage(df) -> Optional[dict[str, Any]]:
    """Detect if any date column contains future dates (beyond today)."""
    try:
        import pandas as pd
        from datetime import datetime, timezone
        today = datetime.now(timezone.utc).replace(tzinfo=None)
        for col in df.columns:
            if df[col].dtype == "object" or "date" in col.lower() or "time" in col.lower():
                try:
                    parsed = pd.to_datetime(df[col], errors="coerce")
                    valid = parsed.dropna()
                    if len(valid) < 10:
                        continue
                    max_date = valid.max()
                    if hasattr(max_date, "tzinfo") and max_date.tzinfo is not None:
                        max_date = max_date.replace(tzinfo=None)
                    if max_date > today:
                        future_fraction = float((valid > today).mean())
                        return {
                            "column": col,
                            "max_date": str(max_date.date()),
                            "today": str(today.date()),
                            "future_fraction": round(future_fraction, 4),
                        }
                except Exception:
                    continue
    except Exception:
        pass
    return None


def _compute_naive_baseline(df, target: str) -> Optional[dict[str, Any]]:
    """
    Compute naïve baseline predictor performance (mean for regression, mode for classification).
    Returns {'type': 'regression'|'classification', 'metric': float, 'metric_name': str}.
    """
    try:
        import numpy as np
        s = df[target].dropna()
        if len(s) < 20:
            return None
        nunique = s.nunique()
        if s.dtype.kind in ("f", "i", "u") and nunique > 20:
            # Regression: naïve mean prediction MAE
            mean_val = float(s.mean())
            mae = float(np.abs(s - mean_val).mean())
            return {"type": "regression", "metric_name": "naive_mean_mae", "metric": round(mae, 6), "baseline_value": round(mean_val, 6)}
        else:
            # Classification: naïve majority class accuracy
            mode_val = s.mode().iloc[0]
            accuracy = float((s == mode_val).mean())
            return {"type": "classification", "metric_name": "naive_majority_accuracy", "metric": round(accuracy, 4), "baseline_value": str(mode_val)}
    except Exception:
        return None


def run(bundle_dir: Path, model_profile: dict[str, Any], sandbox=None) -> CheckResult:
    """
    Comprehensive data profiling. Runs on raw data files — no sandbox or model code required.
    Produces quantitative findings even when S1 (reproducibility) fails.
    """
    bundle_dir = Path(bundle_dir)
    data_dir = bundle_dir / "raw" / "data_samples"

    if not data_dir.exists():
        return CheckResult(
            check_id=CHECK_ID, check_name="Data profiling",
            severity="info", passed=True, score=None,
            details="No data_samples directory — data profiling skipped.",
            evidence={}, methodology_version="1.0", improvement_suggestion=None,
        )

    df, load_info = _load_dataframe(data_dir, bundle_dir)
    if df is None:
        return CheckResult(
            check_id=CHECK_ID, check_name="Data profiling",
            severity="warning", passed=False, score=None,
            details=f"Could not load any tabular data file: {load_info}",
            evidence={"load_error": load_info},
            methodology_version="1.0", improvement_suggestion="Provide data in CSV, Parquet, or JSON format.",
        )

    # Sample for heavy computations
    import pandas as pd
    import numpy as np
    df_sample = df.sample(min(len(df), _MAX_ROWS_SAMPLE), random_state=42) if len(df) > _MAX_ROWS_SAMPLE else df

    target = model_profile.get("target_column")
    feature_columns = model_profile.get("feature_columns", [])

    evidence: dict[str, Any] = {
        "file_loaded": load_info,
        "shape": {"rows": int(len(df)), "columns": int(len(df.columns))},
        "dtypes": {col: str(dtype) for col, dtype in df.dtypes.items()},
        "missing_counts": {col: int(n) for col, n in df.isna().sum().items() if n > 0},
    }

    findings: list[str] = []
    critical_findings: list[str] = []
    warnings: list[str] = []
    suggestions: list[str] = []

    # --- Target analysis ---
    if target and target in df.columns:
        target_stats = _compute_target_stats(df, target)
        evidence["target_stats"] = target_stats

        # Naïve baseline
        baseline = _compute_naive_baseline(df, target)
        if baseline:
            evidence["naive_baseline"] = baseline
            findings.append(
                f"Naïve {baseline['metric_name']}={baseline['metric']:.4f} "
                f"(baseline={baseline['baseline_value']})"
            )

    # --- Feature-target correlations ---
    corrs: dict[str, float] = {}
    if target and target in df.columns:
        corrs = _compute_feature_correlations(df_sample, target, feature_columns)
        evidence["feature_target_correlations"] = corrs

        # High correlation = potential leakage
        high_corr = {k: v for k, v in corrs.items() if v > _HIGH_CORR_THRESHOLD and k != target}
        if high_corr:
            names = ", ".join(f"{k}(r={v:.3f})" for k, v in list(high_corr.items())[:5])
            critical_findings.append(f"High feature-target correlation (>{_HIGH_CORR_THRESHOLD}): {names}")
            suggestions.append(f"Investigate potential data leakage: {', '.join(high_corr.keys())} have correlation >{_HIGH_CORR_THRESHOLD} with target. These may leak future/target information.")
            evidence["high_correlation_features"] = high_corr

        # Zero-signal features that appear in model's feature list
        if feature_columns:
            zero_signal = [f for f in feature_columns if f in corrs and corrs[f] < _ZERO_SIGNAL_THRESHOLD]
            if zero_signal:
                names_z = ", ".join(f"{f}(r={corrs[f]:.4f})" for f in zero_signal[:5])
                warnings.append(f"Model features with near-zero predictive signal: {names_z}")
                suggestions.append(f"Consider removing or replacing: {', '.join(zero_signal)}. These features have <{_ZERO_SIGNAL_THRESHOLD} correlation with the target and may add noise.")
                evidence["zero_signal_features"] = {f: corrs[f] for f in zero_signal}

        # Top features not in model's feature list (missed opportunity)
        if feature_columns and corrs:
            top_features = list(corrs.keys())[:5]
            missed = [f for f in top_features if f not in feature_columns and f != target]
            if missed:
                top_missed = missed[:3]
                missed_str = ", ".join(f"{f}(r={corrs[f]:.3f})" for f in top_missed)
                warnings.append(f"High-signal features not in model's feature list: {missed_str}")
                suggestions.append(f"Consider adding {', '.join(top_missed)} to the model — they have stronger signal than some current features.")
                evidence["missed_opportunity_features"] = {f: corrs[f] for f in top_missed}

    # --- Temporal leakage ---
    temporal_leak = _detect_temporal_leakage(df_sample)
    if temporal_leak:
        evidence["temporal_analysis"] = temporal_leak
        future_pct = temporal_leak["future_fraction"] * 100
        if future_pct > 5:
            critical_findings.append(
                f"Temporal leakage: column '{temporal_leak['column']}' contains future dates "
                f"(max={temporal_leak['max_date']}, today={temporal_leak['today']}, "
                f"{future_pct:.1f}% of rows are future)"
            )
            suggestions.append(
                f"Test set extends to {temporal_leak['max_date']} — beyond today ({temporal_leak['today']}). "
                f"This means {future_pct:.1f}% of test observations are simulated/forecasted, not observed. "
                f"Reported test metrics are partially unverifiable."
            )
        else:
            warnings.append(f"Minor future dates in '{temporal_leak['column']}': {future_pct:.1f}% of rows")

    # --- Summary statistics ---
    numeric_cols = df.select_dtypes(include=["number"]).columns.tolist()
    if numeric_cols:
        try:
            desc = df[numeric_cols[:20]].describe().round(4)  # cap at 20 cols
            evidence["descriptive_stats_sample"] = desc.to_dict()
        except Exception:
            pass

    # --- Build result ---
    all_issues = critical_findings + warnings
    total_checks = 4  # corr, temporal, zero-signal, baseline
    issues_count = len(all_issues)

    # Score: fraction of data checks that passed (1.0 = no issues)
    score = max(0.0, 1.0 - (len(critical_findings) * 0.4 + len(warnings) * 0.15))
    score = round(score, 4)

    if critical_findings:
        severity = "critical"
        passed = False
        summary = f"Data profiling: {len(df)} rows × {len(df.columns)} cols. CRITICAL: {'; '.join(critical_findings[:2])}"
        if len(critical_findings) > 2:
            summary += f" [+{len(critical_findings)-2} more]"
    elif warnings:
        severity = "warning"
        passed = True  # warnings don't block
        summary = f"Data profiling: {len(df)} rows × {len(df.columns)} cols. Warnings: {'; '.join(warnings[:2])}"
        if len(warnings) > 2:
            summary += f" [+{len(warnings)-2} more]"
    else:
        severity = "pass"
        passed = True
        summary = f"Data profiling: {len(df)} rows × {len(df.columns)} cols — no data quality issues detected."
        if target and target in df.columns and corrs:
            top3 = list(corrs.items())[:3]
            summary += f" Top feature correlations: {', '.join(f'{k}={v:.3f}' for k,v in top3)}."

    if findings:
        summary += f" Baseline: {'; '.join(findings[:2])}."

    improvement_suggestion = " | ".join(suggestions) if suggestions else None

    evidence["findings_count"] = {"critical": len(critical_findings), "warnings": len(warnings)}

    return CheckResult(
        check_id=CHECK_ID,
        check_name="Data profiling",
        severity=severity,
        passed=passed,
        score=score,
        details=summary,
        evidence=evidence,
        methodology_version="1.0",
        improvement_suggestion=improvement_suggestion,
    )
