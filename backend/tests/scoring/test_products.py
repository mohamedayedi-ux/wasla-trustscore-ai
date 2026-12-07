"""E5 — adapted products (CONCEPTION.md §9, T11-T12)."""

from datetime import date

from app.modules.scoring import seasonal_calendar as sc
from app.modules.scoring import seasonal_capacity as cap
from app.modules.scoring.behaviour import summarise
from app.modules.scoring.events import triggers_for
from app.modules.scoring.mocks import get_repayment_history
from app.modules.scoring.products import event_advance_cap, recommend
from app.modules.scoring.profiles import detect_profile
from app.modules.wallet.mocks import get_financial_summary
from app.shared.constants import BAYA_ID

TODAY = date(2026, 12, 5)
SMIG = sc.params()["smig_monthly_millimes"]


def offers(fs, sector, today=TODAY, history=None):
    p = detect_profile(fs, sector)
    b = summarise(history or [], p, today)
    a = cap.assess(fs, p, 1_000_000, 12, 0.257, today)
    return {o.code: o for o in recommend(fs, p, b, a, triggers_for(p, today), today)}


def smig_employee(**changes):
    base = get_financial_summary(BAYA_ID).model_copy(update={
        "monthly_income_millimes": SMIG, "monthly_business_expenses_millimes": 0,
        "monthly_personal_expenses_millimes": 400_000, "existing_monthly_debt_millimes": 0,
        "income_stability": 0.95,
    })
    return base.model_copy(update=changes)


def test_artisan_gets_seasonal_credit_capped_by_ladder():
    fs = get_financial_summary(BAYA_ID)
    o = offers(fs, "Artisanat", history=get_repayment_history(BAYA_ID))
    assert o["SEASONAL_CREDIT"].eligible
    assert o["SEASONAL_CREDIT"].cap_millimes == 700_000  # ladder step 2 < seasonal capacity
    assert "SAVINGS_FIRST" in o


def test_t11_unemployed_without_activity_only_savings():
    fs = get_financial_summary(BAYA_ID).model_copy(update={
        "monthly_income_millimes": 0, "monthly_business_expenses_millimes": 0,
        "monthly_personal_expenses_millimes": 300_000, "existing_monthly_debt_millimes": 0,
        "transaction_count": 0,
    })
    o = offers(fs, "sans emploi")
    assert set(o) == {"SAVINGS_FIRST"}


def test_t12_ramadan_advance_for_smig_employee_keeps_dscr():
    fs = smig_employee()
    p = detect_profile(fs, "Salarié")
    o = offers(fs, "Salarié")
    adv = o["EVENT_ADVANCE"]
    assert adv.eligible and adv.cap_millimes > 0
    # Each of the 3 repayments (A/3) fits the capacity (cash / 1.25) of its month.
    first = date(2027, 4, 1)  # month after Ramadan 2027 window (ends 9 March)
    months = cap.project(fs, p, first.year, first.month, 3)
    assert all(adv.cap_millimes / 3 <= m.capacity + 1 for m in months)
    assert event_advance_cap(fs, p, first) >= adv.cap_millimes


def test_student_bourse_advance_is_small():
    fs = get_financial_summary(BAYA_ID).model_copy(update={"monthly_income_millimes": 80_000})
    o = offers(fs, "étudiant")
    assert o["BOURSE_ADVANCE"].cap_millimes == 50_000  # first student step < 50 % tranche (120 DT)


def test_offers_never_exceed_ladder():
    fs = get_financial_summary(BAYA_ID)
    for code, offer in offers(fs, "Artisanat").items():
        if offer.cap_millimes is not None:
            assert offer.cap_millimes <= 300_000  # no history -> first step
