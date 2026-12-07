"""E2 — client profile (CONCEPTION.md §4, T3)."""

import pytest

from app.modules.scoring import ai_engine as engine
from app.modules.scoring.profiles import ProfileType, detect_profile, resolve_sector
from app.modules.wallet.mocks import get_financial_summary
from app.shared.constants import BAYA_ID, MOHAMED_ID


def baya(**changes):
    return get_financial_summary(BAYA_ID).model_copy(update=changes)


@pytest.mark.parametrize(
    "sector,ptype,occupation",
    [
        ("Artisanat", ProfileType.MICRO_ENTREPRENEUR, "artisanat_tourisme"),
        ("artisane potière", ProfileType.MICRO_ENTREPRENEUR, "artisanat_tourisme"),
        ("Infirmière", ProfileType.MICRO_ENTREPRENEUR, "sante"),
        ("Élevage", ProfileType.MICRO_ENTREPRENEUR, "elevage_ovin"),
        ("Agriculture", ProfileType.MICRO_ENTREPRENEUR, "oleiculture"),
        ("Salarié", ProfileType.SALARIE, None),
        ("étudiante", ProfileType.ETUDIANT, None),
        ("sans emploi", ProfileType.SANS_EMPLOI, None),
        ("astronaute", None, None),
        (None, None, None),
    ],
)
def test_resolve_sector(sector, ptype, occupation):
    assert resolve_sector(sector) == (ptype, occupation)


def test_baya_is_an_artisan():
    p = detect_profile(baya(), "Artisanat")
    assert p.profile_type is ProfileType.MICRO_ENTREPRENEUR
    assert p.calendar_key == "artisanat_tourisme"
    assert p.mismatch_reasons == []
    assert p.admissible_income


def test_t3_unemployed_with_regular_sales_switches_to_micro():
    p = detect_profile(baya(), "sans emploi")
    assert p.profile_type is ProfileType.MICRO_ENTREPRENEUR
    assert p.switched_from is ProfileType.SANS_EMPLOI
    assert p.mismatch_reasons


def test_unemployed_without_activity_has_no_admissible_income():
    p = detect_profile(get_financial_summary(MOHAMED_ID), "sans emploi")
    assert p.profile_type is ProfileType.SANS_EMPLOI
    assert not p.admissible_income
    assert p.calendar_key == "sans_emploi"


def test_irregular_salary_is_flagged():
    p = detect_profile(baya(income_stability=0.4), "salarié")
    assert p.profile_type is ProfileType.SALARIE
    assert p.mismatch_reasons


def test_unknown_sector_inferred_from_flows_without_inventing_occupation():
    p = detect_profile(baya(), "astronaute")
    assert p.profile_type is ProfileType.MICRO_ENTREPRENEUR
    assert p.occupation == "commerce_general"
    assert p.mismatch_reasons


def test_profile_never_changes_the_score():
    """P7: profile selects calendars only; score uses FinancialSummary only."""
    f = engine.extract_features(baya())
    assert engine.predict_credit_score(f) == engine.predict_credit_score(engine.extract_features(baya()))
    for sector in ("Artisanat", "Salarié", "étudiant", "Infirmière"):
        detect_profile(baya(), sector)  # no side effect on the engine
    assert engine.predict_credit_score(f) == 79.0
