"""E — monitoring: PSI/CSI and action levels (MODEL_CARD §10)."""

import importlib.util
import random
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "monitoring", Path(__file__).resolve().parents[2] / "ml" / "scoring" / "monitoring.py"
)
mon = importlib.util.module_from_spec(spec)
sys.modules["monitoring"] = mon
spec.loader.exec_module(mon)


def sample(mu, n=5000, seed=1):
    rng = random.Random(seed)
    return [rng.gauss(mu, 10) for _ in range(n)]


def test_identical_population_is_stable():
    ref = sample(60)
    assert mon.psi(ref, sample(60, seed=2)) < mon.STABLE


def test_drift_levels():
    ref = sample(60)
    assert mon.level(mon.psi(ref, sample(63, seed=3))) in ("STABLE", "ANALYSE")
    assert mon.level(mon.psi(ref, sample(75, seed=4))) == "REVALIDATE"


def test_report_with_characteristics():
    ref = {"score": sample(60), "characteristics": {"margin": sample(0.3)}}
    new = {"score": sample(60, seed=5), "characteristics": {"margin": sample(30.0, seed=6)}}
    r = mon.report(ref, new)
    assert r["overall"] == "REVALIDATE"
    assert {i["name"] for i in r["indicators"]} == {"score_psi", "csi_margin"}


def test_empty_reference_rejected():
    with pytest.raises(ValueError):
        mon.psi([], [1, 2])
