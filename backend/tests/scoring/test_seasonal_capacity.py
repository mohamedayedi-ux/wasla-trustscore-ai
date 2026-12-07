"""E3 — seasonal capacity, schedule, stress (CONCEPTION.md §7, T4-T8)."""

from datetime import date

import pytest

from app.modules.scoring import seasonal_calendar as sc
from app.modules.scoring import seasonal_capacity as cap
from app.modules.scoring.affordability import installment
from app.modules.scoring.profiles import detect_profile
from app.modules.wallet.mocks import get_financial_summary
from app.shared.constants import BAYA_ID, MOHAMED_ID

START = date(2026, 4, 15)  # pre-season origination, first installment in May


def baya(**changes):
    return get_financial_summary(BAYA_ID).model_copy(update=changes)


def artisan(fs=None):
    fs = fs or baya()
    return fs, detect_profile(fs, "Artisanat")


def test_t4_mean_monthly_cash_equals_annual_model_on_base_calendar():
    # Year 2030 has no Hijri configuration: pure base calendar, Σ = 12.
    fs, p = artisan()
    months = cap.project(fs, p, 2030, 1, 12)
    mean_cash = sum(m.cash for m in months) / 12
    assert mean_cash == pytest.approx(850_000, abs=1_000)


def test_unknown_inputs_return_none():
    fs, p = artisan(baya(existing_monthly_debt_millimes=None))
    assert cap.project(fs, p, 2026, 5, 12) is None
    assert cap.assess(fs, p, 1_200_000, 12, 0.257, START) is None


def test_t5_seasonal_schedule_invariants():
    fs, p = artisan()
    a = cap.assess(fs, p, 1_200_000, 12, 0.257, START)
    ann = installment(1_200_000, 12, 0.257)
    assert a.total_due == ann * 12
    assert sum(a.schedule.installments) == a.total_due
    assert min(a.schedule.installments) >= int(ann * 0.25)
    assert all(x > 0 for x in a.schedule.installments)
    assert a.schedule.feasible
    # Heavier in high season than in low season.
    by_label = {m.label: d for m, d in zip(a.months, a.schedule.installments)}
    assert by_label["août 2026"] > 5 * by_label["janv. 2027"]


def test_ramadan_2027_in_february_deepens_the_winter_trough():
    fs, p = artisan()
    feb_2027 = cap.project(fs, p, 2027, 2, 1)[0]
    feb_2030 = cap.project(fs, p, 2030, 2, 1)[0]  # no Hijri layer configured
    assert feb_2027.household > feb_2030.household
    assert feb_2027.capacity < feb_2030.capacity


def test_t6_score_independent_of_month():
    from app.modules.scoring import ai_engine as engine

    fs = baya()
    july = engine.predict_credit_score(engine.extract_features(fs))
    cap.assess(fs, detect_profile(fs, "Artisanat"), 1_200_000, 12, 0.257, date(2026, 7, 1))
    january = engine.predict_credit_score(engine.extract_features(fs))
    assert july == january


def test_t8_comfortable_loan_has_dscr_at_least_1_25_every_month():
    fs, p = artisan()
    a = cap.assess(fs, p, 1_200_000, 12, 0.257, START)
    assert a.level == "COMFORTABLE"
    assert a.min_dscr >= sc.params()["dscr_min"]


def test_t7_sector_shock_detects_dependence_on_high_season():
    # Big loan that only the summer can carry: survives the base case, fails the ruined season.
    fs, p = artisan(baya(monthly_business_expenses_millimes=1_400_000))
    a = cap.assess(fs, p, 3_000_000, 12, 0.257, START)
    names = {s.name: s.passed for s in a.stress}
    assert names["Saison ratée (haute saison −40%)"] is False
    assert a.level in ("TIGHT", "UNAFFORDABLE")


def test_too_large_loan_is_unaffordable():
    fs, p = artisan()
    a = cap.assess(fs, p, 20_000_000, 12, 0.257, START)
    assert a.level == "UNAFFORDABLE"
    assert not a.schedule.feasible


def test_max_amount_is_consistent():
    fs, p = artisan()
    a = cap.assess(fs, p, 1_200_000, 12, 0.257, START)
    assert a.max_amount > 0
    at_max = cap.assess(fs, p, a.max_amount, 12, 0.257, START)
    assert all(d <= m.capacity for d, m in zip(at_max.schedule.installments, at_max.months))


def test_unemployed_is_not_eligible():
    fs = get_financial_summary(MOHAMED_ID).model_copy(update={
        "monthly_income_millimes": 0, "monthly_business_expenses_millimes": 0,
        "monthly_personal_expenses_millimes": 300_000, "existing_monthly_debt_millimes": 0,
    })
    p = detect_profile(fs, "sans emploi")
    a = cap.assess(fs, p, 300_000, 6, 0.257, START)
    assert a.level == "NOT_ELIGIBLE"
    assert a.max_amount == 0


def test_one_off_sheep_purchase_reduces_may_capacity():
    fs, p = artisan()
    without = cap.project(fs, p, 2026, 5, 1)[0]
    with_sheep = cap.project(fs, p, 2026, 5, 1, plans_sheep_purchase=True)[0]
    assert with_sheep.one_off == 1_500_000
    assert with_sheep.cash == without.cash - 1_500_000


def test_favorable_start_months_for_artisan_are_before_summer():
    fs, p = artisan()
    months = cap.favorable_start_months(p, 2026)
    assert 4 in months and 5 in months  # April/May: pre-season financing
    assert 10 not in months and 11 not in months


def test_health_profile_favorable_window_is_before_winter():
    fs = baya()
    p = detect_profile(fs, "infirmière")
    months = cap.favorable_start_months(p, 2026)
    assert any(m in months for m in (9, 10, 11))
    assert 6 not in months


def test_schedule_uses_reserve_before_declaring_shortfall():
    # 10 % of the spare capacity of the strong months covers the weak ones.
    sched = cap.build_schedule(total=1200, capacities=[3000, 3000, 10, 10], floor=100)
    assert sum(sched.installments) == 1200
    assert sched.feasible  # months 3-4 above capacity but covered by the reserve
    assert sched.reserve_balance[1] > 0
    short = cap.build_schedule(total=1200, capacities=[1000, 1000, 10, 10], floor=100)
    assert not short.feasible and short.uncovered[-1] > 0  # reserve too small: shortfall shown


def test_weak_seasonality_profiles_keep_a_fixed_annuity():
    fs = baya()
    for sector in ("habillement", "étudiant"):
        p = detect_profile(fs, sector)
        a = cap.assess(fs, p, 600_000, 12, 0.257, START)
        assert len(set(a.schedule.installments[:-1])) == 1, sector  # fixed annuity
        assert any("Saisonnalité faible" in e for e in a.explanations)


def test_strong_seasonality_profiles_get_a_seasonal_schedule():
    fs = baya()
    for sector in ("artisanat", "olives", "élevage"):
        a = cap.assess(fs, detect_profile(fs, sector), 600_000, 12, 0.257, START)
        assert len(set(a.schedule.installments)) > 2, sector


def test_capacity_cv():
    assert cap.capacity_cv([100] * 12) == 0
    assert cap.capacity_cv([0] * 12) == 0
    assert cap.capacity_cv([0, 200] * 6) == pytest.approx(1.0)
