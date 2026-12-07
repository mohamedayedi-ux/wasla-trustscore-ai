"""V2 P0 — "Comprendre mon score": local explanation, guarded AI wording (mocked, offline)."""

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.exceptions import ModuleNotReady
from app.integrations import ai_provider, module_gateway
from app.modules.scoring import copilot, service, understanding
from app.modules.scoring.models import FinancialScore
from app.modules.trust.mocks import get_trust_summary
from app.shared.constants import BAYA_ID, MOHAMED_ID


@pytest.fixture(autouse=True)
def fresh_cache():
    understanding.clear_cache()
    yield
    understanding.clear_cache()


@pytest.fixture
def real_scoring(monkeypatch):
    monkeypatch.setattr(get_settings(), "use_mock_scoring", False)


class FakeProvider:
    def __init__(self, text="Votre profil est favorable, score 79 sur 100. Un conseiller humain décide.", error=None):
        self.text, self.error, self.calls, self.prompts = text, error, 0, []

    def generate_explanation(self, prompt):
        self.calls += 1
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return self.text


@pytest.fixture
def provider(monkeypatch):
    fake = FakeProvider()
    monkeypatch.setattr(ai_provider, "get_ai_provider", lambda: fake)
    return fake


def rows():
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(FinancialScore))


def test_understanding_is_local_client_safe_and_data_driven(client, auth, real_scoring, monkeypatch):
    monkeypatch.setattr(ai_provider, "get_ai_provider", lambda: pytest.fail("no AI call on GET"))
    r = client.get(f"/api/scoring/{BAYA_ID}/understanding", headers=auth())
    assert r.status_code == 200, r.text
    u = r.json()
    assert u["financial_score"] == 79.0 and u["band_code"] == "B" and u["estimated_default_probability"] is None
    assert {f["name"] for f in u["favorable"]} >= {"Régularité des paiements", "Poids des dettes existantes"}
    assert "Épargne de précaution" in {f["name"] for f in u["unfavorable"]}
    text = str(u)
    assert "pts" not in text and "Grille" not in text and "W7_" not in text and "Orientation" not in text
    codes = {a["code"] for a in u["actions"]}
    assert {"BUILD_SAVINGS", "IMPROVE_MARGIN", "VERIFY_OPERATIONS"} <= codes
    assert "MONTHLY_SERIES" in {m["code"] for m in u["missing_data"]}
    assert "2 DT" not in u["capacity_explanation"] and "850 DT" in u["capacity_explanation"]
    assert u["is_mock"] is True and u["is_simulation"] is True


def test_understanding_works_in_mock_scoring_mode(client, auth):
    r = client.get(f"/api/scoring/{BAYA_ID}/understanding", headers=auth())
    assert r.status_code == 200 and r.json()["model_version"].startswith("mock")


def test_insufficient_data_lists_missing_data_and_actions(client, real_scoring):
    u = understanding.build_understanding(MOHAMED_ID)
    assert u.financial_score is None and u.band_code is None
    missing = {m.code for m in u.missing_data}
    assert {"INCOME", "EXISTING_DEBT", "INCOME_STABILITY"} <= missing
    assert {"RECORD_FLOWS", "DECLARE_DEBT"} <= {a.code for a in u.actions}
    assert "indisponible" in u.capacity_explanation


def test_no_sponsor_is_not_penalised(client, real_scoring, monkeypatch):
    base = service.compute_score(BAYA_ID)
    none = get_trust_summary(BAYA_ID).model_copy(update={"verified_evidence_count": 0, "pending_evidence_count": 0,
                                                          "evidence_confidence": None})
    monkeypatch.setattr(module_gateway, "get_trust_summary", lambda _u: none)
    without = service.compute_score(BAYA_ID)
    assert without.financial_score == base.financial_score  # solvency unchanged
    assert without.data_confidence < base.data_confidence  # only reliability moves
    u = understanding.build_understanding(BAYA_ID)
    evidence = next(m for m in u.missing_data if m.code == "EVIDENCE")
    assert "pas une pénalité" in evidence.effect
    assert next(a for a in u.actions if a.code == "ADD_EVIDENCE").effect == "RELIABILITY"


def test_narrative_does_not_change_the_score(client, auth, real_scoring, provider):
    first = client.get(f"/api/scoring/{BAYA_ID}", headers=auth()).json()
    count = rows()
    r = client.post(f"/api/scoring/{BAYA_ID}/explanation", headers=auth())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["explanation"].startswith("Votre profil") and body["score_id"] == first["score_id"]
    assert "score inchangé" in body["guardrails"] and body["is_mock"] is True
    assert rows() == count
    after = client.get(f"/api/scoring/{BAYA_ID}", headers=auth()).json()
    assert (after["score_id"], after["financial_score"]) == (first["score_id"], first["financial_score"])
    # Facts only, no ids or millimes sent to the provider.
    assert str(BAYA_ID) not in provider.prompts[0] and "millimes" not in provider.prompts[0]


def test_narrative_is_cached_for_identical_results(client, auth, real_scoring, provider):
    a = client.post(f"/api/scoring/{BAYA_ID}/explanation", headers=auth()).json()
    b = client.post(f"/api/scoring/{BAYA_ID}/explanation", headers=auth()).json()
    assert provider.calls == 1 and a["cached"] is False and b["cached"] is True


@pytest.mark.parametrize("text, reason", [
    ("Bonne nouvelle : votre crédit est accordé.", "promesse"),
    ("Votre score de 97 sur 100 est excellent.", "nombre absent"),
    ("Vous pouvez emprunter 4 000 DT.", "nombre absent"),
    ("Votre probabilité de défaut est faible.", "probabilité"),
])
def test_guardrails_reject_without_substitute(client, auth, real_scoring, provider, text, reason):
    provider.text = text
    r = client.post(f"/api/scoring/{BAYA_ID}/explanation", headers=auth())
    assert r.status_code == 502 and "garde-fous" in r.json()["detail"] and reason in r.json()["detail"]


def test_negated_disclaimer_is_accepted(client, auth, real_scoring, provider):
    provider.text = "Score 79 sur 100. Aucun crédit n'est garanti : un conseiller décide."
    assert client.post(f"/api/scoring/{BAYA_ID}/explanation", headers=auth()).status_code == 200


@pytest.mark.parametrize("error, status", [
    (HTTPException(429, "AI budget exhausted; no provider request was sent"), 429),
    (HTTPException(503, "OpenAI request failed; retry later. No mock result was substituted."), 503),
    (ModuleNotReady("External AI provider requires a server-side API key"), 501),
])
def test_provider_errors_propagate(client, auth, real_scoring, provider, error, status):
    provider.error = error
    assert client.post(f"/api/scoring/{BAYA_ID}/explanation", headers=auth()).status_code == status


def test_empty_answer_is_an_error(client, auth, real_scoring, provider):
    provider.text = "   "
    assert client.post(f"/api/scoring/{BAYA_ID}/explanation", headers=auth()).status_code == 502


def test_cross_user_access_is_refused(client, auth, provider):
    assert client.get(f"/api/scoring/{MOHAMED_ID}/understanding", headers=auth()).status_code == 403
    assert client.post(f"/api/scoring/{MOHAMED_ID}/explanation", headers=auth()).status_code == 403
    assert client.post(f"/api/scoring/{BAYA_ID}/explanation").status_code == 401
    assert provider.calls == 0


def test_shared_mock_provider_passes_guardrails(client, auth, real_scoring):
    r = client.post(f"/api/scoring/{BAYA_ID}/explanation", headers=auth())
    assert r.status_code == 200 and r.json()["model"] == "mock"


# --- Copilot read-only services -----------------------------------------------------------

class Viewer:
    def __init__(self, id):
        self.id = id


def test_copilot_services_are_owner_only_and_read_only(client, real_scoring):
    count = rows()
    me = Viewer(BAYA_ID)
    score = copilot.latest_authorized_score(me, BAYA_ID)
    assert score.financial_score == 79.0 and all(f.contribution is None for f in score.factors)
    assert copilot.explanatory_factors(me, BAYA_ID) == score.factors
    assert copilot.recommendations(me, BAYA_ID) and copilot.missing_data(me, BAYA_ID)
    assert copilot.financial_calendar(me, BAYA_ID).income_pattern.code == "SEASONAL"
    assert copilot.indicative_capacity(me, BAYA_ID).available_monthly_cashflow_millimes == 850_000
    assert rows() == count
    for fn in (copilot.latest_authorized_score, copilot.copilot_context, copilot.financial_calendar,
               copilot.indicative_capacity, copilot.recommendations):
        with pytest.raises(copilot.ScoringAccessDenied):
            fn(Viewer(MOHAMED_ID), BAYA_ID)
    with pytest.raises(copilot.ScoringAccessDenied):
        copilot.latest_authorized_score(None, BAYA_ID)
