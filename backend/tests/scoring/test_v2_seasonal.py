"""V2 P0 — income patterns, client calendar and the read-only seasonal view for OrderFund."""

import json
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.integrations import module_gateway
from app.modules.scoring import seasonal_view
from app.modules.scoring.income_pattern import classify
from app.modules.scoring.models import FinancialScore
from app.modules.scoring.profiles import detect_profile
from app.modules.scoring.series import parse_payload
from app.modules.wallet.mocks import get_financial_summary
from app.shared.constants import BAYA_ID, MOHAMED_ID

TODAY = date(2026, 12, 5)
FIXTURES = Path(__file__).parent / "fixtures"


def fs(**update):
    return get_financial_summary(BAYA_ID).model_copy(update=update)


def series(name):
    return parse_payload(json.loads((FIXTURES / f"wallet_series_{name}.json").read_text(encoding="utf-8")), today=TODAY)


def pattern(sector, financial=None, s=None, stability=0.82):
    financial = financial or fs()
    return classify(financial, detect_profile(financial, sector), s, stability, 2026)


def test_regular_salaried():
    p = pattern("salarié")
    assert p.code == "REGULAR" and p.basis == "OBSERVED_SUMMARY" and p.low_months == []


def test_seasonal_artisan_without_series_is_a_sector_hypothesis():
    p = pattern("artisane")
    assert p.code == "SEASONAL" and p.low_months_basis == "SECTOR_HYPOTHESIS"
    assert 8 in p.strong_months and 1 in p.low_months
    assert "hypothèse sectorielle" in p.reasons[0]


def test_seasonal_shape_observed_from_twelve_months():
    p = pattern("artisane", s=series("seasonal"))
    assert p.code == "SEASONAL" and p.basis == "OBSERVED_SERIES" and p.low_months_basis == "OBSERVED_SERIES"
    assert 8 in p.strong_months and 2 in p.low_months


def test_agricultural():
    p = pattern("agriculteur")
    assert p.code == "AGRICULTURAL" and 12 in p.strong_months and 6 in p.low_months


def test_irregular_overrides_sector():
    assert pattern("artisane", stability=0.3).code == "IRREGULAR"


def test_insufficient_data_never_invents_a_pattern():
    p = pattern("artisane", financial=fs(monthly_income_millimes=None, transaction_count=2), stability=None)
    assert p.code == "INSUFFICIENT_DATA" and p.low_months == [] and p.basis == "NONE"


def test_regular_series_is_regular_even_for_seasonal_sector():
    p = pattern("artisane", s=series("regular"))
    assert p.code == "REGULAR" and p.basis == "OBSERVED_SERIES"


def _score_rows():
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(FinancialScore))


def test_financing_view_for_funding_is_read_only_and_explained(client):
    before = _score_rows()
    v = seasonal_view.seasonal_financing_view(BAYA_ID, requested_funding_millimes=1_500_000, today=TODAY)
    assert _score_rows() == before  # no write
    assert v.data_status == "PARTIAL" and v.income_pattern.code == "SEASONAL"
    assert len(v.months) == 12 and v.months[0].label == "janv. 2027"
    s = v.schedule
    assert s.schedule_type == "SEASONAL" and sum(m.installment_millimes for m in v.months) == s.total_due_millimes
    assert {st.name.split(" ")[0] for st in s.stress} >= {"Mois", "Revenus", "Saison"}
    sources = {h.code: h.source for h in v.hypotheses}
    assert sources["SEASONAL_SHAPE"] == "SECTOR_HYPOTHESIS" and sources["AVERAGE_INCOME"] == "OBSERVED"
    assert sources["RATE"] == "PARAMETER" and v.is_simulation and v.is_mock
    assert all(m.observed_income_millimes is None for m in v.months)  # no series: nothing "observed"
    assert any("Série mensuelle" in w for w in v.warnings)


def test_financing_view_uses_observed_series(client, monkeypatch):
    payload = json.loads((FIXTURES / "wallet_series_seasonal.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(module_gateway, "get_monthly_income_series", lambda _u: payload, raising=False)
    v = seasonal_view.seasonal_financing_view(BAYA_ID, today=TODAY)
    assert v.data_status == "SUFFICIENT" and v.series.used_months == 14 and v.series.excluded_in_progress == 1
    assert {h.code: h.source for h in v.hypotheses}["SEASONAL_SHAPE"] == "OBSERVED"
    aug = next(m for m in v.months if m.month == 8)
    assert aug.observed_month == "2026-08" and aug.observed_income_millimes > 0 and aug.period == "FAVORABLE"


def test_financing_view_insufficient_data(client):
    v = seasonal_view.seasonal_financing_view(MOHAMED_ID, today=TODAY)
    assert v.data_status == "INSUFFICIENT" and v.schedule is None and v.favorable_start_months == []
    assert all(m.expected_income_millimes is None and m.capacity_millimes is None for m in v.months)
    assert any("Donnée manquante : revenus" in w for w in v.warnings)


def test_debt_unknown_blocks_capacity_without_inventing(client, monkeypatch):
    monkeypatch.setattr(module_gateway, "get_financial_summary", lambda _u: fs(existing_monthly_debt_millimes=None))
    v = seasonal_view.seasonal_financing_view(BAYA_ID, today=TODAY)
    assert v.schedule is None and v.data_status == "INSUFFICIENT"
    assert {h.code: h.source for h in v.hypotheses}["EXISTING_DEBT"] == "UNKNOWN"
    c = seasonal_view.client_calendar(BAYA_ID, today=TODAY)  # client chart needs income only
    assert c.data_status == "PARTIAL" and c.months[0].expected_income_millimes is not None


@pytest.mark.parametrize("kwargs", [
    {"requested_funding_millimes": 0}, {"term_months": 0}, {"term_months": 40}, {"annual_rate": 1.5},
])
def test_financing_view_rejects_invalid_arguments(client, kwargs):
    with pytest.raises(ValueError):
        seasonal_view.seasonal_financing_view(BAYA_ID, today=TODAY, **kwargs)


def test_low_season_stress_is_reported(client):
    v = seasonal_view.seasonal_financing_view(BAYA_ID, requested_funding_millimes=3_000_000, today=TODAY)
    assert v.schedule.within_ladder is False and v.schedule.level in ("TIGHT", "UNAFFORDABLE", "COMFORTABLE")
    assert any(m.period == "DIFFICULT" for m in v.months)


def test_calendar_endpoint_is_client_safe_and_owner_only(client, auth):
    r = client.get(f"/api/scoring/{BAYA_ID}/calendar", headers=auth())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["income_pattern"]["code"] == "SEASONAL" and len(body["months"]) == 12
    assert "capacity_millimes" not in json.dumps(body) and "dscr" not in json.dumps(body).lower()
    assert body["favorable_start_months"] and body["difficult_months"]
    assert client.get(f"/api/scoring/{MOHAMED_ID}/calendar", headers=auth()).status_code == 403
    assert client.get(f"/api/scoring/{BAYA_ID}/calendar").status_code == 401
