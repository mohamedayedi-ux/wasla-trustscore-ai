"""PD activation gate and production monitoring from stored scores."""

from datetime import date

from app.modules.scoring import ai_engine as engine
from app.modules.scoring import monitor
from app.modules.scoring import seasonal_calendar as sc
from app.modules.scoring import service
from app.modules.scoring.refresh import refresh_all
from app.shared.constants import BAYA_ID


def patch_params(monkeypatch, **params):
    patched = dict(sc.config())
    patched["params"] = {**patched["params"], **params}
    monkeypatch.setattr(sc, "config", lambda: patched)


def test_pd_stays_null_by_default(client):
    assert engine.default_probability(79) is None
    assert service.compute_score(BAYA_ID).estimated_default_probability is None


def test_pd_needs_both_table_and_validation(client, monkeypatch):
    table = {"A": 0.02, "B": 0.05, "C": 0.12, "D": 0.30}
    patch_params(monkeypatch, pd_by_band=table, pd_validated=False)
    assert engine.default_probability(79) is None
    patch_params(monkeypatch, pd_by_band=table, pd_validated=True)
    assert engine.default_probability(79) == 0.05
    assert engine.default_probability(None) is None
    assert service.compute_score(BAYA_ID).estimated_default_probability == 0.05


def test_monitor_from_stored_scores(client):
    refresh_all(today=date(2026, 12, 5))
    month = service.utcnow().strftime("%Y-%m")
    result = monitor.monitor(month, month)
    assert result["counts"]["reference"] >= 1
    assert result["overall"] in ("STABLE", "INSUFFICIENT_DATA")


def test_monitor_insufficient_data(client):
    result = monitor.monitor("2020-01", "2020-02")
    assert result["overall"] == "INSUFFICIENT_DATA"
    assert monitor.main(["--reference", "2020-01", "--recent", "2020-02"]) == 0
