"""E4 — event engine (CONCEPTION.md §8, T9-T10)."""

from datetime import date

from app.modules.scoring import ai_engine as engine
from app.modules.scoring import events as ev
from app.modules.scoring.profiles import detect_profile
from app.modules.wallet.mocks import get_financial_summary
from app.shared.constants import BAYA_ID

TODAY = date(2026, 12, 5)


def profile(sector):
    return detect_profile(get_financial_summary(BAYA_ID), sector)


def actions(sector, event, today=TODAY):
    return {t.action for t in ev.triggers_for(profile(sector), today) if t.event == event}


def test_t9_aid_adha_financing_for_breeder_protection_for_employee():
    assert actions("Élevage", "aid_adha") == {ev.FINANCING_WINDOW}
    salarie = actions("Salarié", "aid_adha")
    assert ev.PROTECTION_ALERT in salarie and ev.SAVINGS_NUDGE in salarie
    assert ev.FINANCING_WINDOW not in salarie


def test_breeder_window_opens_8_weeks_before_aid_adha_2027():
    t = next(t for t in ev.triggers_for(profile("Élevage"), TODAY) if t.event == "aid_adha")
    assert t.event_start == date(2027, 5, 17)
    assert (t.event_start - t.start).days == 56
    assert t.end == date(2027, 5, 16)


def test_ramadan_employee_gets_adapted_product_not_more_credit():
    trig = [t for t in ev.triggers_for(profile("Salarié"), TODAY) if t.event == "ramadan"]
    kinds = {t.action for t in trig}
    assert ev.ADAPTED_PRODUCT in kinds and ev.PROTECTION_ALERT in kinds
    assert ev.FINANCING_WINDOW not in kinds
    assert any("Avance" in t.message for t in trig if t.action == ev.ADAPTED_PRODUCT)


def test_pastry_shop_is_beneficiary_of_ramadan():
    assert actions("pâtisserie", "ramadan") == {ev.FINANCING_WINDOW}


def test_artisan_summer_window_is_april_may():
    t = next(t for t in ev.triggers_for(profile("Artisanat"), TODAY) if t.event == "ete")
    assert (t.start, t.end) == (date(2027, 4, 1), date(2027, 5, 31))


def test_cross_year_window_for_olives_in_october():
    t = next(t for t in ev.triggers_for(profile("olives"), date(2026, 9, 20)) if t.event == "olives")
    assert (t.start, t.end) == (date(2026, 10, 1), date(2026, 11, 3))


def test_student_rentree_adapted_product_is_bourse_advance():
    trig = [t for t in ev.triggers_for(profile("étudiant"), date(2027, 8, 20)) if t.event == "rentree"]
    assert any(t.action == ev.ADAPTED_PRODUCT and "bourse" in t.message for t in trig)


def test_horizon_and_expiry():
    for t in ev.triggers_for(profile("Salarié"), TODAY, horizon_days=30):
        assert t.end >= TODAY and (t.start - TODAY).days <= 30


def test_t10_triggers_never_change_the_score():
    fs = get_financial_summary(BAYA_ID)
    before = engine.predict_credit_score(engine.extract_features(fs))
    for sector in ("Artisanat", "Élevage", "Salarié", "étudiant", "Infirmière"):
        ev.triggers_for(profile(sector), TODAY)
    assert engine.predict_credit_score(engine.extract_features(fs)) == before


def test_is_ramadan():
    assert ev.is_ramadan(date(2027, 2, 20))
    assert not ev.is_ramadan(date(2027, 4, 20))
