import pytest

from app.modules.scoring import affordability as aff
from app.modules.wallet.mocks import get_financial_summary
from app.shared.constants import BAYA_ID, MOHAMED_ID


def baya(**changes):
    return get_financial_summary(BAYA_ID).model_copy(update=changes)


def test_annuity_matches_reference():
    # 1 200 DT, 12 months, 25.7 %/year -> 114.462 DT (rounded up to the millime).
    assert aff.installment(1_200_000, 12, 0.257) == 114_462
    assert aff.installment(1_200_000, 12, 0.0) == 100_000
    assert aff.installment(1_000, 3, 0.0) == 334  # rounded up, never understated


def test_inverse_annuity_is_consistent():
    principal = aff.principal_for(114_462, 12, 0.257)
    assert aff.installment(principal, 12, 0.257) <= 114_462
    assert aff.installment(principal + 100, 12, 0.257) > 114_462 - 100


def test_baya_demo_is_comfortable():
    r = aff.assess(BAYA_ID, baya(), 1_200_000, 12, 0.257)
    assert r.level == "COMFORTABLE"
    assert r.available_monthly_cashflow_millimes == 850_000
    assert r.passes_stress_test is True
    assert r.debt_service_ratio_after == pytest.approx(114_462 / 2_200_000, abs=1e-4)
    assert aff.installment(r.max_affordable_amount_millimes, 12, 0.257) <= 425_000
    assert r.is_simulation is True


def test_tight_and_unaffordable_levels():
    tight = aff.assess(BAYA_ID, baya(), 6_000_000, 12, 0.257)  # ~572 DT of 850
    assert tight.level == "TIGHT"
    too_much = aff.assess(BAYA_ID, baya(), 20_000_000, 12, 0.257)
    assert too_much.level == "UNAFFORDABLE"
    assert too_much.passes_stress_test is False


def test_debt_cap_makes_unaffordable_even_with_cashflow():
    summary = baya(existing_monthly_debt_millimes=850_000, monthly_personal_expenses_millimes=0)
    r = aff.assess(BAYA_ID, summary, 1_200_000, 12, 0.257)
    assert r.debt_service_ratio_after > aff.MAX_DEBT_SERVICE_RATIO
    assert r.level == "UNAFFORDABLE"


def test_negative_cashflow_has_no_capacity():
    r = aff.assess(BAYA_ID, baya(monthly_business_expenses_millimes=2_000_000), 500_000, 12, 0.257)
    assert r.level == "UNAFFORDABLE"
    assert r.max_affordable_amount_millimes == 0
    assert r.installment_to_cashflow_ratio is None


def test_unknown_inputs_never_invent_values():
    r = aff.assess(MOHAMED_ID, get_financial_summary(MOHAMED_ID), 1_200_000, 12, 0.257)
    assert r.level == "UNKNOWN"
    assert r.available_monthly_cashflow_millimes is None
    assert r.max_affordable_amount_millimes is None
    assert r.monthly_installment_millimes == 114_462  # loan maths stay available


def test_recommended_term_is_shortest_within_limits():
    r = aff.assess(BAYA_ID, baya(), 4_000_000, 3, 0.257)
    assert r.recommended_term_months is not None and r.recommended_term_months > 3
    limit = aff._monthly_limit(2_200_000, 0, 850_000)
    assert aff.installment(4_000_000, r.recommended_term_months, 0.257) <= limit


def test_api_affordability(client, auth):
    headers = auth()
    ok = client.post(
        "/api/scoring/affordability",
        json={"user_id": str(BAYA_ID), "requested_funding_millimes": 1_200_000},
        headers=headers,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["level"] == "COMFORTABLE"
    assert ok.json()["term_months"] == 12
    forbidden = client.post(
        "/api/scoring/affordability",
        json={"user_id": str(MOHAMED_ID), "requested_funding_millimes": 1_200_000},
        headers=headers,
    )
    assert forbidden.status_code == 403
    for bad in ({"requested_funding_millimes": 0}, {"term_months": 0}, {"term_months": 61}, {"annual_rate": 1.5}):
        body = {"user_id": str(BAYA_ID), "requested_funding_millimes": 1_200_000, **bad}
        assert client.post("/api/scoring/affordability", json=body, headers=headers).status_code == 422
    assert client.post("/api/scoring/affordability", json={}).status_code == 401
