"""E8 — client view, seasonal plan API and agent view (CONCEPTION.md §12, T16)."""

from datetime import date

import pytest

from app.core.config import get_settings
from app.modules.scoring import views
from app.shared.constants import BAYA_ID, MOHAMED_ID


@pytest.fixture
def real_scoring(monkeypatch):
    monkeypatch.setattr(get_settings(), "use_mock_scoring", False)


def test_client_view(client, auth, real_scoring):
    r = client.get(f"/api/scoring/{BAYA_ID}/client-view", headers=auth())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["financial_score"] == 79.0 and body["band_code"] == "B"
    assert body["confidence_level"] == "élevée"
    assert body["profile_label"] == "Micro-entrepreneur — Artisanat / tourisme"
    assert body["improvements"] == ["Épargne de précaution", "Marge de trésorerie mensuelle"]
    assert body["strengths"] == ["Régularité des paiements", "Poids des dettes existantes"]
    assert body["ladder_cap_millimes"] == 700_000 and body["next_ladder_cap_millimes"] == 1_500_000
    assert {r["action"] for r in body["rights"]} == {"CORRECT_DATA", "ADD_EVIDENCE", "HUMAN_REVIEW"}
    assert any(p["code"] == "SEASONAL_CREDIT" for p in body["products"])
    text = str(body)
    assert "Grille" not in text and "W7_" not in text and "Orientation" not in text and "pts" not in text


def test_client_view_requires_owner_and_real_engine(client, auth, real_scoring, monkeypatch):
    assert client.get(f"/api/scoring/{MOHAMED_ID}/client-view", headers=auth()).status_code == 403
    monkeypatch.setattr(get_settings(), "use_mock_scoring", True)
    assert client.get(f"/api/scoring/{BAYA_ID}/client-view", headers=auth()).status_code == 501


def test_seasonal_plan_api(client, auth):
    r = client.post(
        "/api/scoring/seasonal-plan",
        json={"user_id": str(BAYA_ID), "requested_funding_millimes": 1_200_000, "term_months": 12},
        headers=auth(),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["schedule"]) == 12
    assert sum(m["installment_millimes"] for m in body["schedule"]) == body["total_due_millimes"]
    assert body["level"] in ("COMFORTABLE", "TIGHT")
    assert body["within_ladder"] is False  # 1 200 DT > current step 700 DT
    assert not any("capacité mensuelle" in e for e in body["explanations"])  # internal figures hidden


@pytest.mark.parametrize(
    "bad", [{"requested_funding_millimes": 0}, {"term_months": 2}, {"term_months": 40}, {"pupils": -1}]
)
def test_seasonal_plan_validation(client, auth, bad):
    body = {"user_id": str(BAYA_ID), "requested_funding_millimes": 1_200_000, **bad}
    assert client.post("/api/scoring/seasonal-plan", json=body, headers=auth()).status_code == 422


def test_seasonal_plan_forbidden_for_other_user(client, auth):
    body = {"user_id": str(MOHAMED_ID), "requested_funding_millimes": 1_200_000}
    assert client.post("/api/scoring/seasonal-plan", json=body, headers=auth()).status_code == 403


def test_agent_view_contains_everything(client, real_scoring):
    class Request:
        requested_funding_millimes = 1_200_000
        term_months = 12
        annual_rate = 0.257
        plans_sheep_purchase = False
        pupils = 0

    v = views.agent_view(BAYA_ID, today=date(2026, 12, 5), request=Request())
    assert v.profile.calendar == "artisanat_tourisme"
    assert len(v.capacity.months) == 12
    m = v.capacity.months[0]
    assert m.capacity >= 0 and m.installment > 0 and m.reserve >= 0
    codes = {a.name.split(" · ")[0] for a in v.request_alerts}
    assert "W14_LADDER_EXCEEDED" in codes  # 1 200 DT > 700 DT step
    assert "W12_OUTSIDE_WINDOW" in codes  # December is outside the artisan pre-season window
    assert any(f.name.startswith("Orientation") for f in v.score.factors)
    assert v.is_mock is True
    assert views.AgentView.model_validate(v.model_dump()).profile.label == v.profile.label


# ---------- C10: auditor view ----------


def test_audit_view_for_partner(client, auth):
    r = client.get("/api/scoring/audit", headers=auth("partenaire"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["weights"] == {"cashflow_margin": 24, "debt_burden": 18, "savings_buffer": 12,
                               "income_stability": 20, "payment_regularity": 20, "history_depth": 6}
    assert [a["code"].split("_")[0] for a in body["alerts"]] == [f"W{i}" for i in range(1, 18)]
    assert len(body["alerts"]) == 17
    assert all(c["sums_ok"] for c in body["calendars"])
    statuses = {(h["year"], h["event"]): h["status"] for h in body["hijri"]}
    assert statuses[(2026, "aid_adha")] == "official"
    assert any(s == "computed" for s in statuses.values())
    assert body["evaluation"]["cross_section_auc"] is not None
    assert body["evaluation"]["out_of_time_auc"] is not None


def test_audit_view_forbidden_for_customer_and_anonymous(client, auth):
    assert client.get("/api/scoring/audit", headers=auth()).status_code == 403
    assert client.get("/api/scoring/audit").status_code == 401


def test_audit_view_contains_no_personal_data(client, auth):
    text = client.get("/api/scoring/audit", headers=auth("partenaire")).text
    for personal in ("Baya", "baya@", str(BAYA_ID), "user_id", "email"):
        assert personal not in text
