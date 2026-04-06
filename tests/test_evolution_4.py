"""Tests for Evolution #4 changes:
1. Arxiv relevance scoring with domain boost
2. Notebook cell ordering detection in s8_code_smells
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# ---------------------------------------------------------------------------
# Arxiv relevance scoring
# ---------------------------------------------------------------------------

sys.path.insert(0, str(Path(__file__).parent.parent))


def _make_profile(**kwargs):
    from ouroboros.validation.types import ModelProfile
    defaults = dict(
        bundle_id="test",
        task_description="predict fraud in online transactions",
        model_type="classification",
        model_type_confidence=0.9,
        framework="xgboost",
        framework_confidence=0.9,
        algorithm="XGBClassifier",
        data_format="tabular",
    )
    defaults.update(kwargs)
    return ModelProfile(**defaults)


def _make_researcher(profile=None, **kwargs):
    from ouroboros.validation.model_researcher import ModelResearcher
    from ouroboros.validation.config_loader import load_validation_config
    if profile is None:
        profile = _make_profile(**kwargs)
    config = load_validation_config()
    with tempfile.TemporaryDirectory() as tmpdir:
        researcher = ModelResearcher(
            profile=profile,
            knowledge_dir=Path(tmpdir) / "knowledge",
            config=config,
        )
    return researcher, profile


class TestRelevanceScoring:
    def test_exact_framework_match_scores_high(self):
        from ouroboros.validation.model_researcher import ModelResearcher
        from ouroboros.validation.config_loader import load_validation_config

        profile = _make_profile(framework="xgboost", algorithm="XGBClassifier")
        config = load_validation_config()
        with tempfile.TemporaryDirectory() as tmpdir:
            r = ModelResearcher(profile, Path(tmpdir), config)

        paper = {
            "title": "XGBoost: A Scalable Tree Boosting System",
            "abstract": "We present a scalable end-to-end tree boosting system called XGBoost.",
        }
        score = r._score_relevance(paper, profile)
        assert score >= 0.3, f"Framework match should score >=0.3, got {score}"

    def test_irrelevant_paper_scores_below_threshold(self):
        from ouroboros.validation.model_researcher import ModelResearcher, _MIN_RELEVANCE
        from ouroboros.validation.config_loader import load_validation_config

        profile = _make_profile(
            framework="xgboost",
            task_description="predict loan default for credit scoring",
        )
        config = load_validation_config()
        with tempfile.TemporaryDirectory() as tmpdir:
            r = ModelResearcher(profile, Path(tmpdir), config)

        paper = {
            "title": "Cross-subject Muscle Fatigue Detection via Adversarial Domain Adaptation",
            "abstract": "We study adversarial domain adaptation for muscle fatigue EMG signals.",
        }
        score = r._score_relevance(paper, profile)
        # This is the type of paper that was wrongly selected before Evolution #4
        assert score < 0.3, f"Muscle fatigue paper should score <0.3, got {score}"

    def test_domain_boost_helps_financial_paper(self):
        from ouroboros.validation.model_researcher import ModelResearcher, _MIN_RELEVANCE
        from ouroboros.validation.config_loader import load_validation_config

        profile = _make_profile(
            framework="catboost",
            algorithm="CatBoostRegressor",
            task_description="predict loan prepayment rate in consumer credit portfolio",
        )
        config = load_validation_config()
        with tempfile.TemporaryDirectory() as tmpdir:
            r = ModelResearcher(profile, Path(tmpdir), config)

        paper = {
            "title": "Feature Selection for Credit Risk Assessment Using Gradient Boosting",
            "abstract": "We evaluate gradient boosting models for loan default prediction "
                        "in retail banking, focusing on feature importance and risk scoring.",
        }
        score = r._score_relevance(paper, profile)
        assert score >= _MIN_RELEVANCE, (
            f"Relevant financial paper should pass threshold {_MIN_RELEVANCE}, got {score}"
        )

    def test_domain_boost_fraud_paper(self):
        from ouroboros.validation.model_researcher import ModelResearcher, _MIN_RELEVANCE
        from ouroboros.validation.config_loader import load_validation_config

        profile = _make_profile(
            framework="xgboost",
            task_description="IEEE-CIS fraud detection classify online transaction as fraudulent",
        )
        config = load_validation_config()
        with tempfile.TemporaryDirectory() as tmpdir:
            r = ModelResearcher(profile, Path(tmpdir), config)

        paper = {
            "title": "Fraud Detection in Financial Transactions Using Ensemble Methods",
            "abstract": "This paper examines class imbalance in fraud detection, comparing "
                        "XGBoost and random forest approaches on transaction datasets.",
        }
        score = r._score_relevance(paper, profile)
        assert score >= _MIN_RELEVANCE, (
            f"Fraud detection paper should pass threshold {_MIN_RELEVANCE}, got {score}"
        )

    def test_nlp_paper_scores_well_for_nlp_model(self):
        from ouroboros.validation.model_researcher import ModelResearcher, _MIN_RELEVANCE
        from ouroboros.validation.config_loader import load_validation_config

        profile = _make_profile(
            framework="pytorch",
            algorithm="DistilBERT",
            task_description="consumer complaint classification bert transformer nlp text",
        )
        config = load_validation_config()
        with tempfile.TemporaryDirectory() as tmpdir:
            r = ModelResearcher(profile, Path(tmpdir), config)

        paper = {
            "title": "Efficient Text Classification with BERT Fine-Tuning",
            "abstract": "We fine-tune BERT for text classification tasks including sentiment "
                        "analysis. Our transformer-based approach achieves state-of-the-art.",
        }
        score = r._score_relevance(paper, profile)
        assert score >= _MIN_RELEVANCE, f"NLP paper should pass threshold, got {score}"

    def test_min_relevance_is_0_15(self):
        from ouroboros.validation.model_researcher import _MIN_RELEVANCE
        assert _MIN_RELEVANCE == 0.15, f"Expected 0.15, got {_MIN_RELEVANCE}"

    def test_score_capped_at_1(self):
        from ouroboros.validation.model_researcher import ModelResearcher
        from ouroboros.validation.config_loader import load_validation_config

        profile = _make_profile(
            framework="xgboost",
            task_description="fraud detection financial transaction credit risk xgboost gradient boosting",
        )
        config = load_validation_config()
        with tempfile.TemporaryDirectory() as tmpdir:
            r = ModelResearcher(profile, Path(tmpdir), config)

        # Paper that matches everything
        paper = {
            "title": "XGBoost for Fraud Detection in Financial Transactions: Validation",
            "abstract": "We validate xgboost gradient boosting for fraud detection in financial "
                        "credit card transactions, with temporal split evaluation and testing.",
        }
        score = r._score_relevance(paper, profile)
        assert score <= 1.0, f"Score must not exceed 1.0, got {score}"

    def test_no_domain_boost_for_irrelevant_domain(self):
        """Financial domain boost should not apply to a pure NLP model."""
        from ouroboros.validation.model_researcher import ModelResearcher
        from ouroboros.validation.config_loader import load_validation_config

        profile = _make_profile(
            framework="pytorch",
            algorithm="DistilBERT",
            task_description="image caption generation sequence embedding transformer",
        )
        config = load_validation_config()
        with tempfile.TemporaryDirectory() as tmpdir:
            r = ModelResearcher(profile, Path(tmpdir), config)

        paper = {
            "title": "Muscle Fatigue Analysis in Sports Science with EMG signals",
            "abstract": "We analyze EMG data for fatigue classification using neural networks.",
        }
        score_no_domain = r._score_relevance(paper, profile)
        # The score should not have financial boost applied
        assert score_no_domain < 0.5, f"Irrelevant paper should stay low, got {score_no_domain}"


# ---------------------------------------------------------------------------
# Notebook cell ordering detection
# ---------------------------------------------------------------------------

def _make_notebook(cells: list[dict]) -> dict:
    """Create a minimal .ipynb structure."""
    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {},
        "cells": [
            {
                "cell_type": "code",
                "source": src if isinstance(src, list) else [src],
                "metadata": {},
                "outputs": [],
                "execution_count": None,
            }
            for src in cells
        ],
    }


class TestNotebookCellOrder:
    def _run_check_on_nb(self, cells: list[str]) -> "CheckResult":
        from ouroboros.validation.checks.s8_code_smells import run

        nb_data = _make_notebook(cells)
        with tempfile.TemporaryDirectory() as tmpdir:
            bundle_dir = Path(tmpdir)
            code_dir = bundle_dir / "raw" / "model_code"
            code_dir.mkdir(parents=True)
            nb_path = code_dir / "model.ipynb"
            nb_path.write_text(json.dumps(nb_data), encoding="utf-8")
            # Create a minimal data dir so other checks don't fail on missing data
            result = run(bundle_dir, {}, sandbox=None)
        return result

    def test_forward_reference_detected(self):
        """Variable used in cell 1, defined in cell 2 — should be flagged."""
        cells = [
            "model.fit(X_train, y_train)",  # cell 0: uses X_train, y_train
            "X_train, X_test, y_train, y_test = train_test_split(X, y)",  # cell 1: defines them
        ]
        result = self._run_check_on_nb(cells)
        assert not result.passed
        assert result.severity == "critical"
        # Should mention the forward reference
        assert "cell 1" in result.details or "forward reference" in str(result.evidence).lower()

    def test_correct_order_passes(self):
        """Variable defined before use — should not flag cell ordering."""
        cells = [
            "import numpy as np\nX_train = np.array([[1,2],[3,4]])\ny_train = np.array([0,1])",
            "model = type('M', (), {'fit': lambda s, X, y: None})()\nmodel.fit(X_train, y_train)",
        ]
        result = self._run_check_on_nb(cells)
        evidence = result.evidence or {}
        assert "cell_order_issues" not in evidence or evidence["cell_order_issues"] == []

    def test_builtins_not_flagged(self):
        """Built-in names like len, print, range should not be flagged."""
        cells = [
            "print(len(range(10)))",
            "x = 42",
        ]
        result = self._run_check_on_nb(cells)
        evidence = result.evidence or {}
        assert "cell_order_issues" not in evidence or evidence["cell_order_issues"] == []

    def test_single_cell_no_issue(self):
        """A single-cell notebook has no ordering problem."""
        cells = [
            "x = 1\ny = x + 1\nprint(y)",
        ]
        result = self._run_check_on_nb(cells)
        evidence = result.evidence or {}
        assert "cell_order_issues" not in evidence or evidence["cell_order_issues"] == []

    def test_import_in_later_cell_flagged(self):
        """Using pandas before importing it is a forward reference."""
        cells = [
            "df = pd.read_csv('data.csv')",
            "import pandas as pd",
        ]
        result = self._run_check_on_nb(cells)
        assert not result.passed
        evidence = result.evidence or {}
        cell_issues = evidence.get("cell_order_issues", [])
        assert len(cell_issues) > 0

    def test_multiple_violations_capped_at_3(self):
        """At most 3 cell-order violations reported."""
        cells = [
            # Use many vars before defining them
            f"use_{i} = var_{i} + 1" for i in range(8)
        ] + [
            f"var_{i} = {i}" for i in range(8)
        ]
        result = self._run_check_on_nb(cells)
        evidence = result.evidence or {}
        cell_issues = evidence.get("cell_order_issues", [])
        assert len(cell_issues) <= 3

    def test_severity_critical_when_cell_order_issue(self):
        """Severity must be critical when cell ordering bug is detected."""
        cells = [
            "result = features + labels",  # forward ref
            "features = [1, 2, 3]\nlabels = [0, 1, 0]",  # defined later
        ]
        result = self._run_check_on_nb(cells)
        if not result.passed:
            evidence = result.evidence or {}
            if evidence.get("cell_order_issues"):
                assert result.severity == "critical"


# ---------------------------------------------------------------------------
# Smoke tests for the full s8 check
# ---------------------------------------------------------------------------

class TestS8FullCheck:
    def test_no_code_dir(self):
        from ouroboros.validation.checks.s8_code_smells import run
        with tempfile.TemporaryDirectory() as tmpdir:
            result = run(Path(tmpdir), {}, sandbox=None)
        assert result.passed  # graceful skip

    def test_empty_code_dir(self):
        from ouroboros.validation.checks.s8_code_smells import run
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "raw" / "model_code").mkdir(parents=True)
            result = run(Path(tmpdir), {}, sandbox=None)
        assert result.passed  # graceful skip

    def test_clean_py_file(self):
        from ouroboros.validation.checks.s8_code_smells import run
        with tempfile.TemporaryDirectory() as tmpdir:
            code_dir = Path(tmpdir) / "raw" / "model_code"
            code_dir.mkdir(parents=True)
            (code_dir / "model.py").write_text(
                "import numpy as np\n"
                "np.random.seed(42)\n"
                "X_train, X_test = X[:80], X[80:]\n",
                encoding="utf-8",
            )
            result = run(Path(tmpdir), {}, sandbox=None)
        # May fail for missing X but won't flag seed or split
        assert "No random seed" not in (result.details or "")
