"""V2 P0 — typed consumer of the Wallet monthly income series (contract fixtures, offline)."""

import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.integrations import module_gateway
from app.modules.scoring import service
from app.modules.scoring.series import diagnostics, load_income_series, parse_payload
from app.modules.wallet.mocks import get_financial_summary
from app.shared.constants import BAYA_ID, MOHAMED_ID

from .wallet_series_reference import monthly_series_from_transactions

FIXTURES = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 5)
SYNTHETIC = Path(__file__).resolve().parents[3] / "synthetic_dataset" / "data"


def fixture(name):
    return json.loads((FIXTURES / f"wallet_series_{name}.json").read_text(encoding="utf-8"))


def test_in_progress_month_is_excluded_never_extrapolated():
    s = parse_payload(fixture("seasonal"), user_id=BAYA_ID, today=TODAY)
    assert (s.start_year, s.start_month, len(s.values)) == (2025, 10, 14)
    assert s.excluded_in_progress == 1 and s.is_mock is True


def test_current_month_marked_complete_is_still_excluded():
    payload = fixture("seasonal")
    payload["months"][-1]["status"] = "COMPLETE"
    assert len(parse_payload(payload, today=TODAY).values) == 14


def test_not_observed_is_a_gap_and_zero_is_kept():
    s = parse_payload(fixture("gaps"), today=TODAY)
    # April unknown breaks the run: only May-Nov is used; August (observed zero) stays.
    assert (s.start_year, s.start_month, len(s.values)) == (2026, 5, 7)
    assert s.values[3] == 0 and s.zero_months == 1 and s.gaps == 1 and s.dropped_before_gap == 3
    notes = " ".join(diagnostics(s).notes)
    assert "zéro réel" in notes and "dernière période continue" in notes


def test_duplicate_month_is_refused():
    payload = fixture("gaps")
    payload["months"].append(dict(payload["months"][0]))
    with pytest.raises(ValueError, match="double counting"):
        parse_payload(payload)


def test_future_month_and_foreign_user_are_refused():
    payload = fixture("gaps")
    payload["months"].append({"month": "2027-01", "status": "COMPLETE", "income_millimes": 1})
    with pytest.raises(ValueError, match="future"):
        parse_payload(payload, today=TODAY)
    with pytest.raises(ValueError, match="another user"):
        parse_payload(fixture("gaps"), user_id=MOHAMED_ID)


@pytest.mark.parametrize("bad", [
    {"month": "2026-13", "income_millimes": 1},
    {"month": "2026-01", "income_millimes": -5},
    {"month": "2026-01", "income_millimes": 1.5},
])
def test_invalid_points_are_rejected(bad):
    with pytest.raises(ValidationError):
        parse_payload({"months": [bad]})


def test_v1_payload_remains_accepted():
    s = parse_payload({"months": [{"month": "2026-01", "income_millimes": 5}], "is_mock": False})
    assert s.values == [5] and s.is_mock is False


def test_empty_or_unknown_only_series_gives_none():
    assert parse_payload({"months": []}) is None
    assert parse_payload({"months": [{"month": "2026-01", "status": "NOT_OBSERVED"}]}) is None


def test_gateway_series_provenance_reaches_the_score(client, monkeypatch):
    monkeypatch.setattr(module_gateway, "get_monthly_income_series", lambda _u: fixture("seasonal"), raising=False)
    real = get_financial_summary(BAYA_ID).model_copy(update={"is_mock": False})
    monkeypatch.setattr(module_gateway, "get_financial_summary", lambda _u: real)
    assert service.compute_score(BAYA_ID, today=TODAY).is_mock is True  # mock series propagates


def test_gateway_returning_none_keeps_fallback(client, monkeypatch):
    monkeypatch.setattr(module_gateway, "get_monthly_income_series", lambda _u: None, raising=False)
    assert load_income_series(BAYA_ID, get_financial_summary(BAYA_ID), TODAY) is None


def test_gateway_error_propagates(client, monkeypatch):
    def boom(_u):
        raise RuntimeError("wallet down")
    monkeypatch.setattr(module_gateway, "get_monthly_income_series", boom, raising=False)
    with pytest.raises(RuntimeError, match="wallet down"):
        service.compute_score(BAYA_ID, today=TODAY)


def test_reference_producer_excludes_transfers_and_duplicates():
    uid = "7b0e6d1c-0000-4000-8000-000000000099"
    txs = [
        {"transaction_id": "a", "user_id": uid, "transaction_type": "INCOME", "amount_millimes": 100, "created_at": "2026-10-31T23:30:00-01:00"},
        {"transaction_id": "a", "user_id": uid, "transaction_type": "INCOME", "amount_millimes": 100, "created_at": "2026-10-31T23:30:00-01:00"},
        {"transaction_id": "b", "user_id": uid, "transaction_type": "TRANSFER_IN", "amount_millimes": 999, "created_at": "2026-10-10T10:00:00Z"},
        {"transaction_id": "c", "user_id": uid, "transaction_type": "INCOME", "amount_millimes": 50, "created_at": "2026-10-10T10:00:00Z", "status": "REJECTED"},
        {"transaction_id": "d", "user_id": uid, "transaction_type": "EXPENSE", "amount_millimes": 7, "created_at": "2026-08-02T10:00:00Z"},
        {"transaction_id": "e", "user_id": uid, "transaction_type": "INCOME", "amount_millimes": 30, "created_at": "2026-12-01T10:00:00Z"},
    ]
    p = monthly_series_from_transactions(txs, uid, TODAY)
    by = {m["month"]: m for m in p["months"]}
    assert by["2026-08"] == {"month": "2026-08", "status": "COMPLETE", "income_millimes": 0, "transaction_count": 1}
    assert by["2026-09"]["status"] == "NOT_OBSERVED" and by["2026-09"]["income_millimes"] is None
    assert by["2026-10"]["income_millimes"] == 0  # transfer excluded, rejected excluded
    assert by["2026-11"]["income_millimes"] == 100  # 23:30 at UTC-1 is 00:30 UTC on 1 Nov, counted once
    assert by["2026-12"]["status"] == "IN_PROGRESS"
    s = parse_payload(p, today=TODAY)
    assert s.values == [0, 100] and s.gaps == 1


@pytest.mark.skipif(not (SYNTHETIC / "transactions.json").exists(), reason="synthetic dataset absent")
def test_reference_producer_on_synthetic_profiles_is_consistent():
    """Synthetic data, explicit test context only: the series parses for every profile."""
    txs = json.loads((SYNTHETIC / "transactions.json").read_text(encoding="utf-8"))
    users = {t["user_id"] for t in txs}
    parsed = 0
    for uid in sorted(users):
        payload = monthly_series_from_transactions(txs, uid, TODAY)
        series = parse_payload(payload, today=TODAY)
        if series is not None:
            parsed += 1
            assert all(v >= 0 for v in series.values) and series.is_mock
            incoming = sum(t["amount_millimes"] for t in txs if t["user_id"] == uid and t["transaction_type"] == "INCOME"
                           and t["created_at"][:7] < "2026-12")
            assert sum(m["income_millimes"] or 0 for m in payload["months"] if m["status"] == "COMPLETE") <= incoming
    assert parsed >= 40
