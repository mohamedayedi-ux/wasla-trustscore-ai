"""E7 — context alerts W11-W16 and orientation (CONCEPTION.md §11, T15)."""

from datetime import date

from app.modules.scoring import ai_engine as engine
from app.modules.scoring import service
from app.shared.constants import BAYA_ID


def names(result):
    return [f.name.split(" · ")[0] for f in result.factors]


def orientation(result):
    return next(f.name for f in result.factors if f.name.startswith("Orientation"))


def test_t15_application_during_ramadan_raises_w11_and_r2(client):
    in_ramadan = service.compute_score(BAYA_ID, today=date(2027, 2, 20))
    outside = service.compute_score(BAYA_ID, today=date(2027, 4, 20))
    assert "W11_RAMADAN_ORIGINATION" in names(in_ramadan)
    assert "W11_RAMADAN_ORIGINATION" not in names(outside)
    assert orientation(in_ramadan) == "Orientation · R2"
    assert orientation(outside) == "Orientation · R1"
    # Score itself never moves with the calendar (P2).
    assert in_ramadan.financial_score == outside.financial_score


def test_w15_protection_window_for_household_profile(client):
    # Baya is an artisan: Aïd el-Adha 2027 (17 May) burdens her household side.
    r = service.compute_score(BAYA_ID, today=date(2027, 5, 10))
    assert "W15_EVENT_OVERINDEBTEDNESS" in names(r)
    assert names(r)[-1] == "W7_MOCK_INPUT"


def test_context_alert_builder():
    alerts = engine.context_alerts(
        profile_mismatch=["Profil à vérifier."], in_ramadan=False, protection_events=[],
        sector_stress_failed=True, requested_millimes=900_000, ladder_cap_millimes=700_000, outside_window=True,
    )
    codes = {a.name.split(" · ")[0] for a in alerts}
    assert codes == {"W12_OUTSIDE_WINDOW", "W13_SECTOR_STRESS_FAIL", "W14_LADDER_EXCEEDED", "W16_PROFILE_MISMATCH"}
    assert all(a.contribution is None and a.impact == "neutral" for a in alerts)


def test_unemployed_orientation_is_always_r3():
    assert engine.review_orientation(90, 0.9, [], no_admissible_income=True) == "R3"


def test_new_escalating_alerts_lift_r1():
    for code in ("W11_RAMADAN_ORIGINATION", "W13_SECTOR_STRESS_FAIL", "W15_EVENT_OVERINDEBTEDNESS"):
        assert engine.review_orientation(85, 0.8, [code]) == "R2"
