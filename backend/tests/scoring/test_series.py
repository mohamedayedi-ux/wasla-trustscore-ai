"""Seasonal-corrected stability: activation from a monthly series (CONCEPTION §5)."""

import pytest

from app.integrations import module_gateway
from app.modules.scoring import seasonal_calendar as sc
from app.modules.scoring import service
from app.modules.scoring.series import _parse, corrected_stability, load_income_series
from app.modules.wallet.mocks import get_financial_summary
from app.shared.constants import BAYA_ID


def artisan_months(year=2025, scale=2_200_000, ruined_summer=False):
    cal = sc.year_calendar("artisanat_tourisme", year).income
    out = []
    for m, c in enumerate(cal, start=1):
        value = scale * c * (0.5 if ruined_summer and m in (6, 7, 8) else 1)
        out.append({"month": f"{year}-{m:02d}", "income_millimes": int(value)})
    return {"months": out, "is_mock": False}


def stability_factor(result):
    return next(f for f in result.factors if f.name == "Stabilité des revenus")


def test_no_series_keeps_raw_stability(client):
    assert load_income_series(BAYA_ID, get_financial_summary(BAYA_ID)) is None
    r = service.compute_score(BAYA_ID)
    assert "Indice de stabilité des revenus : 82%" in stability_factor(r).explanation


def test_series_from_gateway_activates_seasonal_stability(client, monkeypatch):
    monkeypatch.setattr(module_gateway, "get_monthly_income_series", lambda _u: artisan_months(), raising=False)
    # Raw stability of an artisan following her season would be low; the seasonal one is ~1.
    low_raw = get_financial_summary(BAYA_ID).model_copy(update={"income_stability": 0.55})
    monkeypatch.setattr(module_gateway, "get_financial_summary", lambda _u: low_raw)
    r = service.compute_score(BAYA_ID)
    f = stability_factor(r)
    assert "rythme saisonnier" in f.explanation and "100%" in f.explanation
    without = get_financial_summary(BAYA_ID).model_copy(update={"income_stability": 0.55})
    monkeypatch.setattr(module_gateway, "get_monthly_income_series", lambda _u: {"months": [], "is_mock": False})
    assert service.compute_score(BAYA_ID).financial_score < r.financial_score
    assert without.income_stability == 0.55


def test_ruined_season_is_detected(client):
    good = corrected_stability(get_financial_summary(BAYA_ID), _parse(artisan_months()["months"], False), "artisanat_tourisme")
    bad = corrected_stability(get_financial_summary(BAYA_ID), _parse(artisan_months(ruined_summer=True)["months"], False), "artisanat_tourisme")
    assert good > 0.95 and bad < good - 0.15


def test_short_or_broken_series_falls_back(client):
    fs = get_financial_summary(BAYA_ID)
    short = _parse(artisan_months()["months"][:4], False)
    assert corrected_stability(fs, short, "artisanat_tourisme") is None
    gap = artisan_months()["months"]
    del gap[3]  # April missing: only the most recent consecutive run (May-Dec, 8 months) is kept
    run = _parse(gap, False)
    assert (run.start_year, run.start_month, len(run.values)) == (2025, 5, 8)


def test_weight_blends_raw_and_seasonal(client, monkeypatch):
    fs = get_financial_summary(BAYA_ID).model_copy(update={"income_stability": 0.5})
    series = _parse(artisan_months()["months"], False)
    full = corrected_stability(fs, series, "artisanat_tourisme")
    patched = dict(sc.config())
    patched["params"] = {**patched["params"], "seasonal_stability_weight": 0.5}
    monkeypatch.setattr(sc, "config", lambda: patched)
    half = corrected_stability(fs, series, "artisanat_tourisme")
    assert half == pytest.approx(0.5 + 0.5 * (full - 0.5), abs=1e-3)


def test_series_error_propagates(client, monkeypatch):
    def broken(_u):
        raise RuntimeError("wallet down")

    monkeypatch.setattr(module_gateway, "get_monthly_income_series", broken, raising=False)
    with pytest.raises(RuntimeError):
        service.compute_score(BAYA_ID)


def test_mock_series_marks_result_mock(client, monkeypatch):
    payload = artisan_months()
    payload["is_mock"] = True
    monkeypatch.setattr(module_gateway, "get_monthly_income_series", lambda _u: payload, raising=False)
    assert service.compute_score(BAYA_ID).is_mock is True
