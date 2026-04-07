"""Tests for CheckRegistry auto-discovery of check files not in manifest."""
import json
import sys
from pathlib import Path

import pytest

# Ensure repo is importable
sys.path.insert(0, str(Path(__file__).parent.parent))

from ouroboros.validation.check_registry import CheckRegistry


def _make_registry(tmp_path: Path) -> CheckRegistry:
    """Create a CheckRegistry pointing at a temp dir."""
    repo_dir = tmp_path / "repo"
    (repo_dir / "ouroboros" / "validation" / "checks").mkdir(parents=True)
    return CheckRegistry(repo_dir)


def test_empty_manifest_and_no_checks(tmp_path):
    """Registry with no manifest and no check files returns empty list."""
    reg = _make_registry(tmp_path)
    checks = reg.load_manifest()
    assert checks == []


def test_auto_discovers_check_file_missing_from_manifest(tmp_path):
    """A s{N}_{name}.py file on disk but absent from manifest is auto-discovered."""
    reg = _make_registry(tmp_path)
    checks_dir = tmp_path / "repo" / "ouroboros" / "validation" / "checks"

    # Write a minimal valid check file
    check_py = checks_dir / "s2_test_auto.py"
    check_py.write_text(
        'CHECK_ID = "S2.TEST_AUTO"\nSTAGE = "S2"\nNAME = "Test Auto"\n'
        'DESCRIPTION = "Auto-discovered test check"\nCHECK_TYPE = "deterministic"\n'
        'TAGS = ["always_run"]\n\n'
        'def run(bundle_dir, model_profile, sandbox=None):\n    pass\n',
        encoding="utf-8",
    )

    checks = reg.load_manifest()
    assert len(checks) == 1
    assert checks[0].check_id == "S2.TEST_AUTO"
    assert "always_run" in checks[0].tags


def test_manifest_entry_not_duplicated_by_discovery(tmp_path):
    """If a check is already in the manifest, discovery does not add a duplicate."""
    reg = _make_registry(tmp_path)
    checks_dir = tmp_path / "repo" / "ouroboros" / "validation" / "checks"
    manifest_path = tmp_path / "repo" / "ouroboros" / "validation" / "checks" / "check_manifest.json"

    check_py = checks_dir / "s2_test_dup.py"
    check_py.write_text(
        'CHECK_ID = "S2.TEST_DUP"\nSTAGE = "S2"\nNAME = "Test Dup"\n'
        'DESCRIPTION = "Dup check"\nCHECK_TYPE = "deterministic"\nTAGS = []\n\n'
        'def run(bundle_dir, model_profile, sandbox=None):\n    pass\n',
        encoding="utf-8",
    )
    # Put it in the manifest too
    manifest_path.write_text(json.dumps([{
        "check_id": "S2.TEST_DUP", "stage": "S2", "name": "Test Dup",
        "description": "Dup check", "check_type": "deterministic", "enabled": True,
        "created_by": "system", "created_at": "2026-01-01", "version": 1,
        "tags": [], "implementation_path": "checks/s2_test_dup.py",
    }]), encoding="utf-8")

    checks = reg.load_manifest()
    ids = [c.check_id for c in checks]
    assert ids.count("S2.TEST_DUP") == 1  # no duplicates


def test_file_without_run_function_not_discovered(tmp_path):
    """Files without a run() function are silently skipped."""
    reg = _make_registry(tmp_path)
    checks_dir = tmp_path / "repo" / "ouroboros" / "validation" / "checks"

    bad_py = checks_dir / "s3_no_run.py"
    bad_py.write_text('CHECK_ID = "S3.NO_RUN"\n# No run() function\n', encoding="utf-8")

    checks = reg.load_manifest()
    assert not any(c.check_id == "S3.NO_RUN" for c in checks)


def test_discovery_derives_check_id_from_filename(tmp_path):
    """When no CHECK_ID constant, check_id is derived from filename."""
    reg = _make_registry(tmp_path)
    checks_dir = tmp_path / "repo" / "ouroboros" / "validation" / "checks"

    check_py = checks_dir / "s4_inferred_id.py"
    check_py.write_text(
        '# No CHECK_ID constant\ndef run(bundle_dir, model_profile, sandbox=None):\n    pass\n',
        encoding="utf-8",
    )

    checks = reg.load_manifest()
    assert len(checks) == 1
    assert checks[0].check_id == "S4.INFERRED_ID"
