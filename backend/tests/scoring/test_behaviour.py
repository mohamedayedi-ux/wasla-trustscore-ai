"""E6 — behavioural score and ladder (CONCEPTION.md §10, T13-T14)."""

from datetime import date, timedelta

from app.modules.scoring.behaviour import Installment, LoanHistory, ladder_for, summarise
from app.modules.scoring.mocks import get_repayment_history
from app.modules.scoring.profiles import detect_profile
from app.modules.wallet.mocks import get_financial_summary
from app.shared.constants import BAYA_ID, MOHAMED_ID

TODAY = date(2026, 12, 5)
ARTISAN = detect_profile(get_financial_summary(BAYA_ID), "Artisanat")
STUDENT = detect_profile(get_financial_summary(BAYA_ID), "étudiant")


def loan(loan_id, opened, delays, paid=True):
    inst = []
    for k, d in enumerate(delays):
        due = opened + timedelta(days=30 * (k + 1))
        inst.append(Installment(due, due + timedelta(days=d) if paid else None, 50_000))
    return LoanHistory(loan_id, 300_000, opened, inst)


def test_no_history_starts_at_first_step():
    s = summarise([], ARTISAN, TODAY)
    assert (s.level, s.current_cap, s.next_cap) == (0, 300_000, 700_000)
    assert s.on_time_ratio is None and not s.history_available


def test_t13_repaid_on_time_moves_up_one_step():
    s = summarise([loan("L1", date(2026, 1, 1), [0, 0, 0, 3])], ARTISAN, TODAY)
    assert s.level == 1 and s.current_cap == 700_000
    assert s.max_days_past_due == 3 and s.late_over_tolerance == 0


def test_late_beyond_tolerance_does_not_move_up():
    s = summarise([loan("L1", date(2026, 1, 1), [0, 12, 0])], ARTISAN, TODAY)
    assert s.level == 0 and s.late_over_tolerance == 1


def test_t14_default_moves_down_and_is_recorded():
    history = [loan("L1", date(2025, 1, 1), [0, 0, 0]), loan("L2", date(2026, 1, 1), [0, 35, 0])]
    s = summarise(history, ARTISAN, TODAY)
    assert s.defaulted and s.max_days_past_due == 35
    assert s.level == 0


def test_unpaid_overdue_installment_counts_as_past_due():
    l = LoanHistory("L1", 300_000, date(2026, 10, 1), [Installment(date(2026, 11, 1), None, 50_000)])
    s = summarise([l], ARTISAN, TODAY)
    assert s.max_days_past_due == 34 and s.defaulted


def test_student_ladder_is_smaller_and_capped_at_top():
    assert ladder_for(STUDENT) == [50_000, 100_000, 200_000]
    history = [loan(f"L{i}", date(2024, 1, 1) + timedelta(days=200 * i), [0, 0]) for i in range(5)]
    s = summarise(history, STUDENT, TODAY)
    assert s.current_cap == 200_000 and s.next_cap is None


def test_baya_mock_history():
    s = summarise(get_repayment_history(BAYA_ID), ARTISAN, TODAY)
    assert s.level == 1 and s.on_time_ratio == 1.0
    assert get_repayment_history(MOHAMED_ID) == []


# ---------- C8 finalisation: real history via gateway, regularity, W17, orientation ----------

import pytest

from app.integrations import module_gateway
from app.modules.scoring import ai_engine as engine
from app.modules.scoring import service
from app.modules.scoring.behaviour import blended_regularity, load_history


def payload(delays, opened="2026-01-01", is_mock=False):
    inst = []
    for k, d in enumerate(delays):
        due = date.fromisoformat(opened) + timedelta(days=30 * (k + 1))
        inst.append({"due_on": due.isoformat(), "paid_on": (due + timedelta(days=d)).isoformat(),
                     "amount_millimes": 50_000})
    return {"loans": [{"loan_id": "R1", "principal_millimes": 300_000, "opened_on": opened,
                       "installments": inst}], "is_mock": is_mock}


def test_simulated_history_until_gateway_exposes_it():
    history, is_mock = load_history(BAYA_ID)
    assert is_mock is True and history[0].loan_id == "DEMO-2026-001"


def test_real_history_from_gateway_when_available(monkeypatch):
    monkeypatch.setattr(module_gateway, "get_repayment_history", lambda _u: payload([0, 0, 2]), raising=False)
    history, is_mock = load_history(BAYA_ID)
    assert is_mock is False and history[0].loan_id == "R1" and len(history[0].installments) == 3


def test_real_error_is_never_replaced_by_simulation(monkeypatch):
    def broken(_u):
        raise RuntimeError("OrderFund down")

    monkeypatch.setattr(module_gateway, "get_repayment_history", broken, raising=False)
    with pytest.raises(RuntimeError):
        load_history(BAYA_ID)


def test_regularity_blending():
    s = summarise([loan("L1", date(2026, 1, 1), [0, 0, 0, 20])], ARTISAN, TODAY)
    assert s.repayment_regularity == 0.75  # 3 of 4 within the 7-day tolerance
    assert blended_regularity(0.9, s) == 0.825
    assert blended_regularity(None, s) == 0.75
    short = summarise([loan("L1", date(2026, 10, 1), [0, 0])], ARTISAN, TODAY)
    assert blended_regularity(0.9, short) == 0.9  # fewer than 3 installments: wallet value kept


def test_recency_window():
    old = summarise([loan("L1", date(2024, 1, 1), [0, 40, 0])], ARTISAN, TODAY)
    assert old.defaulted and not old.recent_default
    new = summarise([loan("L1", date(2026, 3, 1), [0, 40, 0])], ARTISAN, TODAY)
    assert new.recent_default


def test_recent_default_gives_w17_and_r3(client, monkeypatch):
    monkeypatch.setattr(module_gateway, "get_repayment_history", lambda _u: payload([0, 40, 0], "2026-06-01"), raising=False)
    r = service.compute_score(BAYA_ID, today=TODAY)
    names = [f.name for f in r.factors]
    assert any(n.startswith("W17_REPAYMENT_INCIDENT · Défaut récent") for n in names)
    assert "Orientation · R3" in names


def test_recent_late_gives_r2(client, monkeypatch):
    monkeypatch.setattr(module_gateway, "get_repayment_history", lambda _u: payload([0, 12, 0], "2026-06-01"), raising=False)
    r = service.compute_score(BAYA_ID, today=TODAY)
    names = [f.name for f in r.factors]
    assert any(n.startswith("W17_REPAYMENT_INCIDENT · Retards récents") for n in names)
    assert "Orientation · R2" in names


def test_bad_repayments_lower_the_score_through_regularity(client, monkeypatch):
    good = service.compute_score(BAYA_ID, today=TODAY).financial_score
    monkeypatch.setattr(module_gateway, "get_repayment_history", lambda _u: payload([20, 20, 20, 20], "2026-04-01"), raising=False)
    bad = service.compute_score(BAYA_ID, today=TODAY).financial_score
    assert bad < good == 79.0


def test_orientation_recent_default_overrides_good_score():
    assert engine.review_orientation(90, 0.9, [], recent_default=True) == "R3"
