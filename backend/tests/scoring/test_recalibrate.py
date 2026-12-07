"""Recalibration pipeline: quality checks, PD by band, acceptance gates (never auto-applied)."""

import importlib.util
import sys
from pathlib import Path

import pytest

for lib in ("sklearn", "xgboost", "shap", "pandas", "numpy"):
    pytest.importorskip(lib)  # ML extras (requirements-ai.txt) are optional in CI

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

TRAINING = Path(__file__).resolve().parents[2] / "ml" / "scoring" / "training"
sys.path.insert(0, str(TRAINING))
spec = importlib.util.spec_from_file_location("recalibrate", TRAINING / "recalibrate.py")
rc = importlib.util.module_from_spec(spec)
sys.modules["recalibrate"] = rc
spec.loader.exec_module(rc)


def small_frame(n=200, seed=1):
    rng = np.random.default_rng(seed)
    return pd.DataFrame({
        "cohort": ["2025"] * (n // 2) + ["2026"] * (n - n // 2),
        "sector": rng.choice(["artisanat", "salarié", "infirmière"], n),
        "period_months": 12, "transaction_count": 48,
        "monthly_income_millimes": rng.integers(800_000, 3_000_000, n),
        "monthly_business_expenses_millimes": rng.integers(0, 900_000, n),
        "monthly_personal_expenses_millimes": rng.integers(200_000, 700_000, n),
        "existing_monthly_debt_millimes": rng.integers(0, 300_000, n),
        "savings_millimes": rng.integers(0, 3_000_000, n),
        "income_stability": rng.uniform(0.4, 1, n).round(3),
        "payment_regularity": rng.uniform(0.4, 1, n).round(3),
        "verified_transactions_ratio": rng.uniform(0, 1, n).round(3),
        "default_12m": rng.integers(0, 2, n),
    })


def test_quality_rejects_missing_columns():
    with pytest.raises(ValueError, match="colonnes manquantes"):
        rc.quality(small_frame().drop(columns=["default_12m"]))


def test_wilson_interval():
    lo, hi = rc.wilson(10, 100)
    assert lo < 0.10 < hi
    assert rc.wilson(0, 0) == (0.0, 1.0)


def test_pd_bands_partition_the_population():
    scores = np.array([95, 85, 75, 65, 55, 45, 35, 5, np.nan])
    y = np.array([0, 0, 0, 1, 0, 1, 1, 1, 0])
    table = rc.pd_by_band(scores, y)
    assert sum(v["n"] for v in table.values()) == 8  # NaN excluded, no overlap
    assert table["A"]["n"] == 2 and table["D"]["n"] == 2


def test_small_dataset_is_no_go_and_never_applied(tmp_path, monkeypatch):
    result = rc.run(small_frame())
    report = result["report"]
    assert report["decision"] == "NO-GO"
    assert "min_rows" in report["failed_gates"]
    assert result["candidate"]["pd_validated"] is False  # always False: a committee validates


def test_single_cohort_is_flagged_not_out_of_time():
    df = small_frame()
    df["cohort"] = "2025"
    report = rc.run(df)["report"]
    assert report["split"]["out_of_time"] is False
    assert "out_of_time_split" in report["failed_gates"]
