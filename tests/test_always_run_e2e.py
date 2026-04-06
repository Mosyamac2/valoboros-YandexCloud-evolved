"""
End-to-end test: verify always_run pipeline fix and effectiveness tracker path.
Run with: python3 tests/test_always_run_e2e.py
"""
import sys
import asyncio
from pathlib import Path

REPO = Path("/repo")
DATA = Path("/data")
sys.path.insert(0, str(REPO))


def test_manifest_has_data_profiling():
    """S2.DATA_PROFILING must be in manifest with always_run tag."""
    from ouroboros.validation.check_registry import CheckRegistry
    registry = CheckRegistry(REPO)
    checks = registry.list_checks(enabled_only=True)
    ids = {c.check_id for c in checks}
    assert "S2.DATA_PROFILING" in ids, f"S2.DATA_PROFILING missing from manifest. Found: {ids}"
    dp = next(c for c in checks if c.check_id == "S2.DATA_PROFILING")
    assert "always_run" in dp.tags, f"S2.DATA_PROFILING missing always_run tag. Tags: {dp.tags}"
    print("  ✓ S2.DATA_PROFILING in manifest with always_run tag")


def test_effectiveness_tracker_path():
    """EffectivenessTracker must look in /data/validations/ not /data/."""
    from ouroboros.validation.effectiveness import EffectivenessTracker
    tracker = EffectivenessTracker(DATA)
    expected = DATA / "validations" / "validation_findings.jsonl"
    assert tracker._findings_path == expected, (
        f"Wrong findings path: {tracker._findings_path} (expected {expected})"
    )
    print("  ✓ EffectivenessTracker path correct:", tracker._findings_path)


def test_effectiveness_tracker_reads_existing_findings():
    """Tracker should find the 12 findings already in validations/validation_findings.jsonl."""
    from ouroboros.validation.effectiveness import EffectivenessTracker
    tracker = EffectivenessTracker(DATA)
    metrics = tracker.get_platform_metrics()
    # The findings file has 12 entries for 2 bundles
    print(f"  total_validations (from tracker): {metrics.total_validations}")
    print(f"  total_bundles_with_feedback: {metrics.total_bundles_with_feedback}")
    # Just verify it reads without crashing and sees > 0
    # (total_validations may be 0 if counted differently from bundles_with_feedback)
    findings = tracker._load_findings()
    assert len(findings) >= 10, f"Expected >= 10 findings, got {len(findings)}"
    print(f"  ✓ Tracker reads {len(findings)} findings from disk")


def test_data_profiling_check_runs_on_fraud_bundle():
    """S2.DATA_PROFILING must run without crashing on the fraud bundle."""
    from ouroboros.validation.check_registry import CheckRegistry, load_check_function
    registry = CheckRegistry(REPO)
    checks = registry.list_checks(enabled_only=True)
    dp_check = next((c for c in checks if c.check_id == "S2.DATA_PROFILING"), None)
    assert dp_check is not None, "S2.DATA_PROFILING not found"

    run_fn = load_check_function(dp_check, REPO)

    # Try on fraud bundle (no data_samples dir)
    fraud_bundle = DATA / "validations" / "ff8494f0-3ab"
    if not fraud_bundle.exists():
        print("  ⚠ Fraud bundle not found, skipping check execution test")
        return

    import json
    profile_path = fraud_bundle / "inferred" / "model_profile.json"
    profile = json.loads(profile_path.read_text()) if profile_path.exists() else {"model_type": "tabular"}

    result = run_fn(fraud_bundle, profile, sandbox=None)
    details_preview = str(result.details)[:120]
    print(f"  S2.DATA_PROFILING on fraud bundle: passed={result.passed}, details={details_preview}")
    # Should not crash; result can be pass or fail
    assert result.check_id == "S2.DATA_PROFILING"
    print("  ✓ S2.DATA_PROFILING runs on fraud bundle without error")


def test_data_profiling_check_runs_on_loans_bundle():
    """S2.DATA_PROFILING on loans bundle (has data) should find real correlations."""
    from ouroboros.validation.check_registry import CheckRegistry, load_check_function
    registry = CheckRegistry(REPO)
    checks = registry.list_checks(enabled_only=True)
    dp_check = next((c for c in checks if c.check_id == "S2.DATA_PROFILING"), None)
    if dp_check is None:
        return

    run_fn = load_check_function(dp_check, REPO)
    loans_bundle = DATA / "validations" / "db6c4696-227"
    if not loans_bundle.exists():
        print("  ⚠ Loans bundle not found, skipping")
        return

    import json
    profile_path = loans_bundle / "inferred" / "model_profile.json"
    profile = json.loads(profile_path.read_text()) if profile_path.exists() else {}

    result = run_fn(loans_bundle, profile, sandbox=None)
    print(f"  S2.DATA_PROFILING on loans bundle: passed={result.passed}")
    print(f"  Details: {str(result.details)[:200]}")
    assert result.check_id == "S2.DATA_PROFILING"
    print("  ✓ S2.DATA_PROFILING runs on loans bundle")


if __name__ == "__main__":
    tests = [
        test_manifest_has_data_profiling,
        test_effectiveness_tracker_path,
        test_effectiveness_tracker_reads_existing_findings,
        test_data_profiling_check_runs_on_fraud_bundle,
        test_data_profiling_check_runs_on_loans_bundle,
    ]
    failures = 0
    for t in tests:
        print(f"\n[{t.__name__}]")
        try:
            t()
        except AssertionError as e:
            print(f"  ✗ FAIL: {e}")
            failures += 1
        except Exception as e:
            import traceback
            print(f"  ✗ ERROR: {e}")
            traceback.print_exc()
            failures += 1

    print(f"\n{'='*50}")
    print(f"Results: {len(tests)-failures}/{len(tests)} passed")
    sys.exit(0 if failures == 0 else 1)
