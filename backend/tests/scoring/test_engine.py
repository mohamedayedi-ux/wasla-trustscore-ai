import pytest

from app.core.config import get_settings
from app.core.exceptions import ModuleNotReady
from app.integrations import module_gateway
from app.modules.scoring import ai_engine as engine
from app.modules.trust.mocks import get_trust_summary
from app.modules.wallet.mocks import get_financial_summary
from app.shared.constants import BAYA_ID, MOHAMED_ID
from app.shared.contracts import ScoreFactor, ScoreResult


class Profile:
    sector = "artisanat"


def baya(**changes):
    return get_financial_summary(BAYA_ID).model_copy(update=changes)


# ---------- engine unit tests ----------


def test_baya_score_is_bounded_and_explained():
    features = engine.extract_features(baya(), Profile())
    score = engine.predict_credit_score(features)
    assert 0 <= score <= 100
    assert features.available_monthly_cashflow_millimes == 850_000
    factors = engine.explain_prediction(features)
    assert len(factors) == len(engine.WEIGHTS)
    # Contributions are points vs a neutral 50 baseline: they add up to the score.
    total = sum(f.contribution for f in factors if f.contribution is not None)
    assert score == pytest.approx(50 + total, abs=0.5)


def test_missing_income_is_not_zero():
    features = engine.extract_features(baya(monthly_income_millimes=None), Profile())
    assert features.available_monthly_cashflow_millimes is None
    assert features.cashflow_margin is None
    assert engine.predict_credit_score(features) is None


def test_missing_debt_keeps_cashflow_unknown_but_scores():
    features = engine.extract_features(baya(existing_monthly_debt_millimes=None))
    assert features.available_monthly_cashflow_millimes is None
    assert engine.predict_credit_score(features) is not None
    debt = next(
        f for f in engine.explain_prediction(features) if f.name == engine.LABELS["debt_burden"]
    )
    assert debt.contribution is None and debt.impact == "neutral"


def test_too_few_signals_gives_no_score():
    summary = baya(
        income_stability=None,
        payment_regularity=None,
        verified_transactions_ratio=None,
        savings_millimes=None,
        existing_monthly_debt_millimes=None,
    )
    assert engine.predict_credit_score(engine.extract_features(summary)) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"existing_monthly_debt_millimes": 50_000_000},
        {"monthly_income_millimes": 0},
        {"savings_millimes": 10**12},
        {"income_stability": 0.0, "payment_regularity": 0.0, "verified_transactions_ratio": 0.0},
        {"income_stability": 1.0, "payment_regularity": 1.0, "verified_transactions_ratio": 1.0},
    ],
)
def test_extreme_values_stay_bounded(changes):
    summary = baya(**changes)
    score = engine.predict_credit_score(engine.extract_features(summary))
    assert score is None or 0 <= score <= 100
    confidence = engine.calculate_data_confidence(summary, get_trust_summary(BAYA_ID))
    assert 0 <= confidence <= 1


def test_confidence_uses_evidence_without_crashing_on_null():
    with_trust = engine.calculate_data_confidence(baya(), get_trust_summary(BAYA_ID), Profile())
    no_evidence = get_trust_summary(BAYA_ID).model_copy(update={"evidence_confidence": None})
    without = engine.calculate_data_confidence(baya(), no_evidence, Profile())
    assert 0 <= without < with_trust <= 1
    assert engine.calculate_data_confidence(baya(), None) <= without


def test_empty_profile_has_low_confidence():
    summary = get_financial_summary(MOHAMED_ID)
    assert engine.predict_credit_score(engine.extract_features(summary)) is None
    assert engine.calculate_data_confidence(summary, get_trust_summary(MOHAMED_ID)) == 0


# ---------- API in real mode (USE_MOCK_SCORING=false, dependencies mocked) ----------


@pytest.fixture
def real_scoring(monkeypatch):
    monkeypatch.setattr(get_settings(), "use_mock_scoring", False)


def test_predict_persists_and_get_returns_it(client, auth, real_scoring):
    headers = auth()
    created = client.post("/api/scoring/predict", json={"user_id": str(BAYA_ID)}, headers=headers)
    assert created.status_code == 200, created.text
    result = ScoreResult.model_validate(created.json())
    assert result.model_version == engine.MODEL_VERSION
    assert result.estimated_default_probability is None
    assert result.is_simulation is True
    assert result.is_mock is True  # inputs come from wallet/trust mocks
    assert result.status == "SIMULATED"

    fetched = client.get(f"/api/scoring/{BAYA_ID}", headers=headers).json()
    assert fetched["score_id"] == str(result.score_id)
    assert fetched["financial_score"] == result.financial_score

    factors = client.get(f"/api/scoring/{BAYA_ID}/explanation", headers=headers)
    assert factors.status_code == 200
    assert [ScoreFactor.model_validate(f) for f in factors.json()]


def test_get_ignores_seeded_mock_row(client, auth, real_scoring):
    body = client.get(f"/api/scoring/{BAYA_ID}", headers=auth()).json()
    assert body["model_version"] == engine.MODEL_VERSION


def test_user_without_data_gets_insufficient_data(client, auth, real_scoring):
    body = client.get(f"/api/scoring/{MOHAMED_ID}", headers=auth("mohamed")).json()
    assert body["status"] == "INSUFFICIENT_DATA"
    assert body["financial_score"] is None
    assert body["available_monthly_cashflow_millimes"] is None


def test_simulate_adds_capacity_factor_without_persisting(client, auth, real_scoring):
    headers = auth()
    response = client.post(
        "/api/scoring/simulate",
        json={"user_id": str(BAYA_ID), "requested_funding_millimes": 1_200_000},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert "Capacité indicative" in response.json()["factors"][-1]["name"]
    assert "1.4 mois" in response.json()["factors"][-1]["explanation"]


def test_owner_and_auth_enforced(client, auth, real_scoring):
    headers = auth()
    assert client.get(f"/api/scoring/{MOHAMED_ID}", headers=headers).status_code == 403
    assert (
        client.post("/api/scoring/predict", json={"user_id": str(MOHAMED_ID)}, headers=headers).status_code
        == 403
    )
    assert client.get(f"/api/scoring/{BAYA_ID}").status_code == 401
    assert (
        client.post(
            "/api/scoring/simulate",
            json={"user_id": str(BAYA_ID), "requested_funding_millimes": 0},
            headers=headers,
        ).status_code
        == 422
    )


def test_dependency_error_is_visible_not_mocked(client, auth, real_scoring, monkeypatch):
    def broken(_user_id):
        raise ModuleNotReady("wallet down")

    monkeypatch.setattr(module_gateway, "get_financial_summary", broken)
    response = client.post("/api/scoring/predict", json={"user_id": str(BAYA_ID)}, headers=auth())
    assert response.status_code == 501
    assert "wallet down" in response.text


# ---------- S2: bands, confidence levels, alerts ----------


@pytest.mark.parametrize(
    "score,code",
    [(100, "A"), (80, "A"), (79.9, "B"), (60, "B"), (59.9, "C"), (40, "C"), (39.9, "D"), (0, "D")],
)
def test_score_bands(score, code):
    assert engine.score_band(score)[0] == code


def test_no_band_without_score():
    assert engine.score_band(None) is None


@pytest.mark.parametrize("value,level", [(1, "élevée"), (0.7, "élevée"), (0.69, "moyenne"), (0.4, "moyenne"), (0.39, "faible"), (0, "faible")])
def test_confidence_levels(value, level):
    assert engine.confidence_level(value) == level


def codes(summary, confidence=0.8, trust=None, is_mock=False):
    alerts = engine.build_alerts(engine.extract_features(summary), confidence, trust, is_mock)
    assert all(a.impact == "neutral" and a.contribution is None for a in alerts)
    return {a.name.split(" · ")[0] for a in alerts}


def test_baya_real_inputs_have_no_alert():
    assert codes(baya()) == set()


def test_w1_high_debt():
    assert "W1_HIGH_DEBT" in codes(baya(existing_monthly_debt_millimes=900_001))
    assert "W1_HIGH_DEBT" not in codes(baya(existing_monthly_debt_millimes=880_000))


def test_w2_negative_cashflow():
    assert "W2_NEGATIVE_CASHFLOW" in codes(baya(monthly_business_expenses_millimes=1_750_000))
    assert "W2_NEGATIVE_CASHFLOW" not in codes(baya(existing_monthly_debt_millimes=None))


def test_w3_short_history():
    assert "W3_SHORT_HISTORY" in codes(baya(period_months=2))
    assert "W3_SHORT_HISTORY" in codes(baya(transaction_count=11))


def test_w4_low_confidence():
    assert "W4_LOW_CONFIDENCE" in codes(baya(), confidence=0.39)
    assert "W4_LOW_CONFIDENCE" not in codes(baya(), confidence=0.4)


def test_w5_trust_anomaly_does_not_change_score():
    trust = get_trust_summary(BAYA_ID).model_copy(update={"anomaly_flags": ["UNUSUAL_CYCLE"]})
    assert "W5_TRUST_ANOMALY" in codes(baya(), trust=trust)


def test_w6_mostly_declared_ignores_unknown():
    assert "W6_MOSTLY_DECLARED" in codes(baya(verified_transactions_ratio=0.1))
    assert "W6_MOSTLY_DECLARED" not in codes(baya(verified_transactions_ratio=None))


def test_w7_mock_input():
    assert "W7_MOCK_INPUT" in codes(baya(), is_mock=True)


def test_gateway_read_never_writes(real_scoring):
    """Other modules call the gateway inside their own transaction: it must not persist."""
    from sqlalchemy import func, select
    from app.core.database import SessionLocal
    from app.core.models import FinancialScore

    def count():
        with SessionLocal() as db:
            return db.scalar(select(func.count()).select_from(FinancialScore))

    before = count()
    result = module_gateway.get_score_result(BAYA_ID)
    assert result.model_version == engine.MODEL_VERSION
    assert count() == before


def test_real_scoring_inside_funding_flow():
    """Regression: funding assessment with real scoring must not lock the database."""
    import subprocess, sys, os

    env = {**os.environ, "USE_MOCK_SCORING": "false"}
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/funding", "tests/integration"],
        capture_output=True, text=True, env=env,
    )
    assert run.returncode == 0, run.stdout[-2000:]


# ---------- S5b: anti-gaming ----------


def test_v13_evidence_never_changes_the_score():
    """Verified share only moves data_confidence (decision after synthetic fairness audit)."""
    declared = engine.extract_features(baya(verified_transactions_ratio=0.0))
    verified = engine.extract_features(baya(verified_transactions_ratio=1.0))
    assert engine.predict_credit_score(declared) == engine.predict_credit_score(verified)
    assert "verified_transactions" not in engine.WEIGHTS
    trust = get_trust_summary(BAYA_ID)
    assert engine.calculate_data_confidence(
        baya(verified_transactions_ratio=0.0), trust
    ) < engine.calculate_data_confidence(baya(verified_transactions_ratio=1.0), trust)


def test_haircut_is_configurable_for_ablation(monkeypatch):
    monkeypatch.setattr(engine, "DECLARED_INCOME_WEIGHT", 0.8)
    f = engine.extract_features(baya(verified_transactions_ratio=0.0))
    assert f.prudent_income_millimes == 1_760_000
    assert f.available_monthly_cashflow_millimes == 850_000  # raw value never altered


def test_weights_sum_to_100():
    assert sum(engine.WEIGHTS.values()) == 100


def test_w8_low_activity_for_income():
    assert "W8_LOW_ACTIVITY_FOR_INCOME" in codes(baya(transaction_count=11))
    assert "W8_LOW_ACTIVITY_FOR_INCOME" not in codes(baya(transaction_count=12))


def test_w9_unusual_savings():
    assert "W9_UNUSUAL_SAVINGS" in codes(baya(savings_millimes=24 * 2_200_000 + 1))
    assert "W9_UNUSUAL_SAVINGS" not in codes(baya(savings_millimes=24 * 2_200_000))


def test_w10_expenses_understated():
    assert "W10_EXPENSES_UNDERSTATED" in codes(
        baya(monthly_business_expenses_millimes=100_000, monthly_personal_expenses_millimes=100_000)
    )
    assert "W10_EXPENSES_UNDERSTATED" not in codes(
        baya(monthly_personal_expenses_millimes=None, monthly_business_expenses_millimes=0)
    )


# ---------- v2: expert points grid, reason codes, review orientation ----------


def test_grid_max_points_equal_weights():
    for key, (_, table) in engine.GRID.items():
        assert max(p for _, p, _ in table) == engine.WEIGHTS[key]
    assert engine.WEIGHTS["history_depth"] == 3 + 3


@pytest.mark.parametrize("key", list(engine.GRID))
def test_grid_is_monotone(key):
    mode, _ = engine.GRID[key]
    values = [i / 100 for i in range(0, 101)] if key != "savings_buffer" else [i / 10 for i in range(0, 60)]
    pts = [engine.grid_points(key, v)[0] for v in values]
    if mode == "ge":
        assert pts == sorted(pts), key
    else:
        assert pts == sorted(pts, reverse=True), key


@pytest.mark.parametrize(
    "key,value,points",
    [
        ("cashflow_margin", 0.50, 24), ("cashflow_margin", 0.4999, 22), ("cashflow_margin", -0.01, 0),
        ("debt_burden", 0.0, 18), ("debt_burden", 0.10, 15), ("debt_burden", 0.4, 3), ("debt_burden", 0.41, 0),
        ("savings_buffer", 3.0, 12), ("savings_buffer", 0.0, 0), ("savings_buffer", 0.01, 2),
        ("income_stability", 0.9, 20), ("income_stability", 0.49, 0),
    ],
)
def test_grid_boundaries(key, value, points):
    assert engine.grid_points(key, value)[0] == points


def test_baya_grid_v2():
    f = engine.extract_features(baya())
    assert f.points == {
        "cashflow_margin": 19, "debt_burden": 18, "savings_buffer": 2,
        "income_stability": 16, "payment_regularity": 20, "history_depth": 4,
    }
    assert engine.predict_credit_score(f) == 79.0
    assert engine.reason_codes(f) == [("Épargne de précaution", 10), ("Marge de trésorerie mensuelle", 5)]


def test_missing_characteristic_is_removed_from_possible_points():
    f = engine.extract_features(baya(savings_millimes=None))
    # (19 + 18 + 16 + 20 + 4) / (100 - 12) * 100
    assert engine.predict_credit_score(f) == round(100 * 77 / 88, 1)


@pytest.mark.parametrize(
    "score,confidence,codes,expected",
    [
        (85, 0.8, [], "R1"), (65, 0.7, [], "R1"), (65, 0.69, [], "R2"), (50, 0.9, [], "R2"),
        (30, 0.9, [], "R3"), (90, 0.3, [], "R3"), (None, 0.9, [], "R3"),
        (85, 0.8, ["W1_HIGH_DEBT"], "R2"), (85, 0.8, ["W5_TRUST_ANOMALY"], "R2"),
        (85, 0.8, ["W7_MOCK_INPUT", "W6_MOSTLY_DECLARED"], "R1"),
    ],
)
def test_review_orientation_matrix(score, confidence, codes, expected):
    assert engine.review_orientation(score, confidence, codes) == expected


# ---------- agent (full) vs client (redacted) views ----------


def full_factors(user_id=BAYA_ID):
    from app.modules.scoring import service

    return service.predict_and_store(user_id).factors


def test_agent_view_has_synthesis_orientation_and_alerts(client, auth, real_scoring):
    factors = [f.model_dump() for f in full_factors()]
    assert factors[0]["name"] == "Synthèse · Bande B"
    assert "Épargne de précaution (−10 pts)" in factors[0]["explanation"]
    assert factors[1]["name"] == "Orientation · R1"
    assert factors[-1]["name"].startswith("W7_MOCK_INPUT")


def test_anomaly_alert_keeps_score(client, auth, real_scoring, monkeypatch):
    from app.modules.scoring import service

    before = service.compute_score(BAYA_ID)
    flagged = get_trust_summary(BAYA_ID).model_copy(update={"anomaly_flags": ["DUPLICATE_SPONSOR"]})
    monkeypatch.setattr(module_gateway, "get_trust_summary", lambda _u: flagged)
    after = service.compute_score(BAYA_ID)
    assert after.financial_score == before.financial_score
    assert any(f.name.startswith("W5_TRUST_ANOMALY") for f in after.factors)


def test_insufficient_data_still_explains(client, auth, real_scoring):
    from app.modules.scoring import service

    names = [f.name for f in service.compute_score(MOHAMED_ID).factors]
    assert names[0] == "Synthèse · Données insuffisantes"
    assert any(n.startswith("W3_SHORT_HISTORY") for n in names)
    assert any(n.startswith("W4_LOW_CONFIDENCE") for n in names)


def test_t16_client_api_is_redacted(client, auth, real_scoring):
    headers = auth()
    for response in (
        client.post("/api/scoring/predict", json={"user_id": str(BAYA_ID)}, headers=headers),
        client.get(f"/api/scoring/{BAYA_ID}", headers=headers),
    ):
        body = response.json()
        assert response.status_code == 200
        assert body["financial_score"] == 79.0  # the score itself is shown
        for f in body["factors"]:
            assert f["contribution"] is None
            assert "Grille" not in f["explanation"] and "pts" not in f["explanation"]
            assert not f["name"].startswith("W") and not f["name"].startswith("Orientation")
    factors = client.get(f"/api/scoring/{BAYA_ID}/explanation", headers=headers).json()
    assert all(f["contribution"] is None for f in factors)


def test_redaction_keeps_contract_and_words():
    from app.modules.scoring.views import redact

    full = ScoreResult.model_validate({
        "user_id": str(BAYA_ID), "score_id": str(BAYA_ID), "financial_score": 79.0, "data_confidence": 0.77,
        "available_monthly_cashflow_millimes": 850000, "estimated_default_probability": None,
        "model_version": "x", "status": "SIMULATED", "calculated_at": "2026-12-05T00:00:00Z",
        "is_simulation": True, "is_mock": True,
        "factors": [
            {"name": "Synthèse · Bande B", "impact": "neutral", "contribution": None,
             "explanation": "Profil favorable. Principaux axes d'amélioration : Épargne (−10 pts)."},
            {"name": "Orientation · R1", "impact": "neutral", "contribution": None, "explanation": "x"},
            {"name": "Régularité des paiements", "impact": "positive", "contribution": 10.0,
             "explanation": "Indice : 90%. Grille : 20/20 pts (tranche ≥ 90 %)."},
            {"name": "W7_MOCK_INPUT · Données", "impact": "neutral", "contribution": None, "explanation": "x"},
        ],
    })
    red = redact(full)
    assert [f.name for f in red.factors] == ["Synthèse · Bande B", "Régularité des paiements"]
    assert red.factors[0].explanation.endswith("Épargne.")
    assert red.factors[1].explanation == "Indice : 90%."
    assert red.financial_score == 79.0



# ---------- C: seasonal stability (CONCEPTION §5) ----------


def _series(calendar_key, year, noise=None):
    from app.modules.scoring import seasonal_calendar as sc

    cal = sc.year_calendar(calendar_key, year)
    base = [round(2_000_000 * c) for c in cal.income]
    if noise:
        base = [round(v * (1 + e)) for v, e in zip(base, noise)]
    return base


def test_seasonal_artisan_following_her_season_is_stable():
    series = _series("artisanat_tourisme", 2026)
    raw_cv = (sum((x - sum(series) / 12) ** 2 for x in series) / 12) ** 0.5 / (sum(series) / 12)
    assert 1 - raw_cv < 0.75  # raw stability penalises the season
    assert engine.seasonal_stability(series, "artisanat_tourisme", 2026, 1) == pytest.approx(1.0, abs=1e-6)


def test_off_season_shortfall_lowers_seasonal_stability():
    noise = [0, 0, 0, 0, 0, -0.5, -0.5, -0.5, 0, 0, 0, 0]  # a ruined summer
    s = engine.seasonal_stability(_series("artisanat_tourisme", 2026, noise), "artisanat_tourisme", 2026, 1)
    assert s < 0.8


def test_seasonal_stability_needs_enough_months_and_income():
    assert engine.seasonal_stability([1, 2, 3], "salarie", 2026, 1) is None
    assert engine.seasonal_stability([0] * 12, "salarie", 2026, 1) is None


def test_seasonal_stability_replaces_raw_stability_in_features():
    f = engine.extract_features(baya(income_stability=0.4), None, seasonal_income_stability=0.95)
    assert f.income_stability == 0.95
    assert engine.extract_features(baya(income_stability=0.4)).income_stability == 0.4
