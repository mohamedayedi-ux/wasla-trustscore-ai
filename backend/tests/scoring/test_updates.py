"""C11 — updates: fingerprint refresh, monthly snapshot, version change, batch, history."""

from datetime import date, timedelta

import pytest

from app.core.config import get_settings
from app.integrations import module_gateway
from app.modules.scoring import refresh as batch
from app.modules.scoring import seasonal_calendar as sc
from app.modules.scoring import service
from app.modules.wallet.mocks import get_financial_summary
from app.shared.constants import BAYA_ID, MOHAMED_ID

TODAY = date(2026, 12, 5)


@pytest.fixture
def real_scoring(monkeypatch):
    monkeypatch.setattr(get_settings(), "use_mock_scoring", False)


def test_unchanged_inputs_keep_the_same_version(client):
    first, outcome1 = service.refresh(BAYA_ID, today=TODAY)
    second, outcome2 = service.refresh(BAYA_ID, today=TODAY)
    assert outcome1 == "created" and outcome2 == "unchanged"
    assert first.score_id == second.score_id


def test_new_operation_creates_a_new_version(client, monkeypatch):
    first, _ = service.refresh(BAYA_ID, today=TODAY)
    richer = get_financial_summary(BAYA_ID).model_copy(update={"savings_millimes": 4_500_000})
    monkeypatch.setattr(module_gateway, "get_financial_summary", lambda _u: richer)
    second, outcome = service.refresh(BAYA_ID, today=TODAY)
    assert outcome == "updated" and second.score_id != first.score_id
    assert second.financial_score > first.financial_score  # more savings -> more points


def test_monthly_snapshot_after_31_days(client):
    service.refresh(BAYA_ID, today=TODAY)
    # Same inputs, but the stored version is older than 31 days at this read.
    stored = service._latest_record(BAYA_ID)[0]
    later = stored.calculated_at.date() + timedelta(days=service.SNAPSHOT_MAX_AGE_DAYS)
    _, outcome = service.refresh(BAYA_ID, today=later)
    assert outcome == "updated"


def test_configuration_change_invalidates_scores(client, monkeypatch):
    service.refresh(BAYA_ID, today=TODAY)
    patched = dict(sc.config())
    patched["version"] = "seasonal-config-test"
    monkeypatch.setattr(sc, "config", lambda: patched)
    _, outcome = service.refresh(BAYA_ID, today=TODAY)
    assert outcome == "updated"


def test_event_window_change_creates_a_new_version(client):
    service.refresh(BAYA_ID, today=date(2027, 4, 20))
    _, outcome = service.refresh(BAYA_ID, today=date(2027, 5, 10))  # Aïd el-Adha protection window
    assert outcome == "updated"


def test_gateway_read_is_fresh_but_never_writes(client, monkeypatch):
    stored, _ = service.refresh(BAYA_ID, today=service.utcnow().date())
    assert service.get_score_result(BAYA_ID).score_id == stored.score_id  # current: stable id
    richer = get_financial_summary(BAYA_ID).model_copy(update={"savings_millimes": 4_500_000})
    monkeypatch.setattr(module_gateway, "get_financial_summary", lambda _u: richer)
    fresh = service.get_score_result(BAYA_ID)
    assert fresh.financial_score > stored.financial_score
    assert len(service.score_history(BAYA_ID)) == 2  # seeded mock row + one stored version


def test_batch_refresh_reports_counts(client):
    first = batch.refresh_all(today=TODAY)
    second = batch.refresh_all(today=TODAY)
    assert first["users"] == 3 and first["failed"] == 0
    assert first["created"] == 3
    assert second["unchanged"] == 3 and second["created"] == second["updated"] == 0


def test_batch_reports_failures_without_hiding_them(client, monkeypatch):
    def broken(user_id, today=None):
        if user_id == MOHAMED_ID:
            raise RuntimeError("wallet down")
        return service.refresh.__wrapped__(user_id, today) if hasattr(service.refresh, "__wrapped__") else (None, "unchanged")

    monkeypatch.setattr(service, "refresh", broken)
    report = batch.refresh_all(today=TODAY)
    assert report["failed"] == 1 and report["failures"][0]["error"] == "RuntimeError"


def test_history_endpoint(client, auth, real_scoring):
    headers = auth()
    client.post("/api/scoring/predict", json={"user_id": str(BAYA_ID)}, headers=headers)
    r = client.get(f"/api/scoring/{BAYA_ID}/history", headers=headers)
    assert r.status_code == 200, r.text
    items = r.json()
    assert items[0]["financial_score"] == 79.0 and items[0]["band_code"] == "B"
    assert "factors" not in items[0]
    assert all(not i["model_version"].startswith("mock") for i in items)
    assert client.get(f"/api/scoring/{MOHAMED_ID}/history", headers=headers).status_code == 403
