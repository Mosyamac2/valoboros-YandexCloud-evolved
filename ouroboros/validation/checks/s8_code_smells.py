"""S8 check: deterministic code analysis for common ML code smells."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from ouroboros.validation.types import CheckResult

CHECK_ID = "S8.CODE_SMELLS"

# Patterns to flag
_HARDCODED_PATH_RE = re.compile(r'''['"](/[a-zA-Z]|[A-Z]:\\)[\w/\\.-]+['"]''')
_NO_RANDOM_SEED = re.compile(r'random_state|random\.seed|np\.random\.seed|torch\.manual_seed|seed=')
_TRAIN_TEST_SPLIT = re.compile(r'train_test_split|\.split\(|cross_val|KFold|StratifiedKFold')


def run(bundle_dir: Path, model_profile: dict[str, Any], sandbox=None) -> CheckResult:
    code_dir = Path(bundle_dir) / "raw" / "model_code"
    if not code_dir.exists():
        return CheckResult(
            check_id=CHECK_ID, check_name="Code smells",
            severity="info", passed=True, score=None,
            details="No model code directory.", evidence={},
            methodology_version="seed", improvement_suggestion=None,
        )

    findings: list[str] = []
    evidence: dict[str, Any] = {}
    all_code = ""

    for f in sorted(code_dir.rglob("*")):
        if f.suffix == ".py":
            try:
                content = f.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            all_code += content + "\n"

            # Hardcoded absolute paths
            for m in _HARDCODED_PATH_RE.finditer(content):
                path_str = m.group(0)
                findings.append(f"Hardcoded path in {f.name}: {path_str}")

        elif f.suffix == ".ipynb":
            try:
                import json
                nb = json.loads(f.read_text(encoding="utf-8"))
                for cell in nb.get("cells", []):
                    if cell.get("cell_type") == "code":
                        src = "".join(cell.get("source", []))
                        all_code += src + "\n"
                        for m in _HARDCODED_PATH_RE.finditer(src):
                            findings.append(f"Hardcoded path in {f.name}: {m.group(0)}")

                # Check for notebook cell ordering issues
                cell_order_issues = _check_notebook_cell_order(f, nb)
                findings.extend(cell_order_issues)
                if cell_order_issues:
                    evidence.setdefault("cell_order_issues", []).extend(cell_order_issues)
            except Exception:
                continue

    if not all_code.strip():
        return CheckResult(
            check_id=CHECK_ID, check_name="Code smells",
            severity="info", passed=True, score=None,
            details="No readable code found.", evidence={},
            methodology_version="seed", improvement_suggestion=None,
        )

    # Check for missing random seed
    if not _NO_RANDOM_SEED.search(all_code):
        findings.append("No random seed set — results may not be reproducible")

    # Check for missing train/test split
    if not _TRAIN_TEST_SPLIT.search(all_code):
        findings.append("No visible train/test split or cross-validation")

    if findings:
        evidence["findings"] = findings
        # Cell order issues are critical — notebook can't be reproduced
        cell_order = evidence.get("cell_order_issues", [])
        severity = "critical" if cell_order else "warning"
        return CheckResult(
            check_id=CHECK_ID, check_name="Code smells",
            severity=severity, passed=False,
            score=None,
            details=f"{len(findings)} code smell(s) found: {'; '.join(findings[:5])}",
            evidence=evidence, methodology_version="seed",
            improvement_suggestion="; ".join(findings[:5]),
        )

    return CheckResult(
        check_id=CHECK_ID, check_name="Code smells",
        severity="pass", passed=True, score=None,
        details="No code smells detected.",
        evidence={}, methodology_version="seed", improvement_suggestion=None,
    )


def _check_notebook_cell_order(notebook_path: Path, nb: dict[str, Any]) -> list[str]:
    """Detect forward-reference bugs: variable used in cell N before defined in cell N+k.

    Strategy: walk cells in order, collecting all assignment targets (defined names).
    For each cell, check if it loads any names not yet in the cumulative defined set
    and not built-in. Flag the first 3 such violations.

    This catches the exact bug found in the consumer loans model:
      - Cell 8 references `features` (used in model.fit)
      - Cell 9 defines `features = [...]`
    A clean top-to-bottom run fails with NameError.
    """
    cells = [
        c for c in nb.get("cells", [])
        if c.get("cell_type") == "code"
    ]
    if len(cells) < 2:
        return []

    defined: set[str] = set()
    issues: list[str] = []

    # Python built-ins — these are always available, don't flag them
    import builtins
    builtins_set = set(dir(builtins))

    for cell_idx, cell in enumerate(cells):
        src = "".join(cell.get("source", []))
        if not src.strip() or src.strip().startswith("#"):
            continue
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue

        # Collect names USED in this cell (Load context)
        loaded: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                loaded.add(node.id)

        # Check for forward references: loaded but not yet defined and not built-in
        forward_refs = loaded - defined - builtins_set
        if forward_refs:
            # Filter to names that WILL be defined in a later cell (true forward refs)
            later_defined: set[str] = set()
            for future_cell in cells[cell_idx + 1:]:
                future_src = "".join(future_cell.get("source", []))
                try:
                    future_tree = ast.parse(future_src)
                except SyntaxError:
                    continue
                for node in ast.walk(future_tree):
                    if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign,
                                         ast.FunctionDef, ast.ClassDef, ast.Import,
                                         ast.ImportFrom)):
                        for target_name in _get_assigned_names(node):
                            later_defined.add(target_name)

            true_forward = forward_refs & later_defined
            if true_forward:
                sample = sorted(true_forward)[:3]
                issues.append(
                    f"{notebook_path.name} cell {cell_idx + 1}: uses "
                    f"{sample} before they are defined (forward reference — "
                    f"clean top-to-bottom run will fail with NameError)"
                )
                if len(issues) >= 3:
                    break

        # Collect names DEFINED in this cell (store to cumulative set)
        for node in ast.walk(tree):
            for name in _get_assigned_names(node):
                defined.add(name)

    return issues


def _get_assigned_names(node: ast.AST) -> list[str]:
    """Extract variable names being assigned/defined in an AST node."""
    names: list[str] = []
    if isinstance(node, ast.Assign):
        for target in node.targets:
            names.extend(_names_from_target(target))
    elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        names.extend(_names_from_target(node.target))
    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        names.append(node.name)
    elif isinstance(node, ast.Import):
        for alias in node.names:
            names.append(alias.asname or alias.name.split(".")[0])
    elif isinstance(node, ast.ImportFrom):
        for alias in node.names:
            if alias.name != "*":
                names.append(alias.asname or alias.name)
    elif isinstance(node, ast.For):
        names.extend(_names_from_target(node.target))
    elif isinstance(node, ast.With):
        for item in node.items:
            if item.optional_vars:
                names.extend(_names_from_target(item.optional_vars))
    return names


def _names_from_target(target: ast.AST) -> list[str]:
    """Recursively extract all names from an assignment target."""
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        result: list[str] = []
        for elt in target.elts:
            result.extend(_names_from_target(elt))
        return result
    if isinstance(target, ast.Starred):
        return _names_from_target(target.value)
    return []
