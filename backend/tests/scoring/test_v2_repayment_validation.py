"""V2 P1 — repayment boundaries and functional validation on the synthetic dataset.

The synthetic dataset is used ONLY as explicit test input (never wired to the gateway, never a
training set). No default label is derived from the score; default_probability stays null.
"""

import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from app.modules.scoring import ai_engine
from app.modules.scoring.behaviour import Installment, LoanHistory, summarise
from app.modules.scoring.profiles import detect_profile
from app.modules.scoring.views import redact
from app.shared.contracts import FinancialSummary, ScoreResult, TrustSummary
from app.modules.wallet.mocks import get_financial_summary
from app.shared.constants import BAYA_ID

TODAY = date(2026, 12, 5)
DATA = Path(__file__).resolve().parents[3] / "synthetic_dataset" / "data"
needs_dataset = pytest.mark.skipif(not (DATA / "manifest.json").exists(), reason="synthetic dataset absent")
PROFILE = detect_profile(get_financial_summary(BAYA_ID), "artisane")


def one_loan(*installments):
    return [LoanHistory("L1", 600_000, date(2026, 1, 1), list(installments))]


def inst(due, paid=None):
    return Installment(due=due, paid=paid, amount=100_000)


DUE = date(2026, 6, 1)


@pytest.mark.parametrize("delay, late, default", [
    (0, False, False), (7, False, False), (8, True, False),
    (29, True, False), (30, True, True), (31, True, True),
])
def test_delay_boundaries(delay, late, default):
    from datetime import timedelta

    s = summarise(one_loan(inst(DUE, DUE + timedelta(days=delay))), PROFILE, TODAY, is_mock=True)
    assert s.max_days_past_due == delay
    assert (s.late_over_tolerance == 1) is late
    assert s.defaulted is default
    assert s.installments_due == 1 and s.on_time_ratio == (1.0 if delay == 0 else 0.0)


def test_unpaid_past_due_counts_days_until_today():
    s = summarise(one_loan(inst(date(2026, 9, 12))), PROFILE, TODAY)
    assert s.max_days_past_due == (TODAY - date(2026, 9, 12)).days == 84 and s.defaulted and s.recent_default


def test_future_installment_is_not_due_and_not_late():
    s = summarise(one_loan(inst(date(2026, 12, 15))), PROFILE, TODAY)
    assert s.installments_due == 0 and s.max_days_past_due == 0 and not s.defaulted
    assert s.on_time_ratio is None and s.repayment_regularity is None


def test_absent_history_is_neutral_first_step():
    s = summarise([], PROFILE, TODAY, is_mock=False)
    assert not s.history_available and s.level == 0 and s.current_cap == 300_000
    assert s.repayment_regularity is None and s.on_time_ratio is None and not s.defaulted
    assert s.reasons == ["Aucun historique de remboursement : premier palier."]


def test_ladder_moves_on_boundaries():
    from datetime import timedelta

    def repaid(delay):
        return LoanHistory(f"L{delay}", 300_000, date(2026, 1, 1),
                           [inst(date(2026, 2, 1), date(2026, 2, 1) + timedelta(days=delay))])

    assert summarise([repaid(7)], PROFILE, TODAY).level == 1  # within tolerance: next step
    assert summarise([repaid(8)], PROFILE, TODAY).level == 0  # over tolerance: no step
    two = [repaid(0), LoanHistory("late", 300_000, date(2026, 3, 1), [inst(date(2026, 4, 1), date(2026, 5, 1))])]
    assert summarise(two, PROFILE, TODAY).level == 0  # 30 days: step lowered


@needs_dataset
def test_synthetic_oracle_profile_12():
    exp = json.loads((DATA / "repayment_expectations.json").read_text(encoding="utf-8"))
    ref = date.fromisoformat(exp["reference_date"])
    for row in exp["installments"]:
        i = Installment(date.fromisoformat(row["due_on"]),
                        date.fromisoformat(row["paid_on"]) if row["paid_on"] else None, row["amount_millimes"])
        counted = i.due <= ref
        assert counted is row["counted_as_due"]
        dpd = i.days_past_due(ref) if counted else 0
        assert dpd == row["expected_days_past_due"]
        assert (dpd >= exp["default_days"]) is row["expected_default"]
        assert (dpd > exp["tolerance_days"]) is row["expected_late_over_tolerance"]


# --- Scoring validation on the synthetic population (functional, not performance) ----------

def _summaries():
    rows = json.loads((DATA / "expected_financial_summaries.json").read_text(encoding="utf-8"))
    trust = {t["user_id"]: t for t in json.loads((DATA / "expected_trust_summaries.json").read_text(encoding="utf-8"))}
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    out = []
    for r in rows:
        fs = FinancialSummary(**{k: v for k, v in r.items() if k != "active_months"}, calculated_at=now)
        t = trust[r["user_id"]]
        ts = TrustSummary(user_id=t["user_id"], verified_evidence_count=t["verified_evidence_count"],
                          pending_evidence_count=t["pending_evidence_count"],
                          evidence_confidence=None if t["verified_evidence_count"] == 0 else 0.8,
                          anomaly_flags=t["anomaly_flags"], calculated_at=now, is_mock=True)
        out.append((fs, ts))
    return out


def _score(fs, ts):
    f = ai_engine.extract_features(fs)
    return ai_engine.predict_credit_score(f), ai_engine.calculate_data_confidence(fs, ts), f


@needs_dataset
def test_synthetic_scores_are_bounded_reproducible_and_never_invent_values():
    pairs = _summaries()
    assert len(pairs) == 55
    scored = 0
    for fs, ts in pairs:
        s1, c1, f = _score(fs, ts)
        s2, c2, _ = _score(fs, ts)
        assert (s1, c1) == (s2, c2)  # deterministic
        assert 0 <= c1 <= 1
        if fs.monthly_income_millimes is None:
            assert s1 is None  # missing income never becomes zero
            continue
        scored += 1
        assert s1 is None or 0 <= s1 <= 100
        for key, attr in (("debt_burden", "existing_monthly_debt_millimes"), ("savings_buffer", "savings_millimes")):
            if getattr(fs, attr) is None:
                assert f.sub_scores[key] is None  # unknown is excluded, not penalised
        assert ai_engine.default_probability(s1) is None
    assert scored >= 40


@needs_dataset
def test_evidence_and_sponsors_move_reliability_not_solvency():
    for fs, ts in _summaries():
        bare = ts.model_copy(update={"verified_evidence_count": 0, "pending_evidence_count": 0,
                                     "evidence_confidence": None, "anomaly_flags": []})
        s_with, c_with, _ = _score(fs, ts)
        s_bare, c_bare, _ = _score(fs, bare)
        assert s_with == s_bare  # no sponsor = no automatic penalty on the score
        if ts.verified_evidence_count and not ts.anomaly_flags:
            assert c_with >= c_bare


@needs_dataset
def test_small_income_perturbation_is_stable():
    moved = []
    for fs, ts in _summaries():
        if not fs.monthly_income_millimes:
            continue
        s, _, _ = _score(fs, ts)
        s2, _, _ = _score(fs.model_copy(update={"monthly_income_millimes": int(fs.monthly_income_millimes * 1.01)}), ts)
        if s is not None and s2 is not None:
            moved.append(abs(s - s2))
    assert moved and max(moved) <= 8  # tranche grid: bounded jumps only
    assert sum(moved) / len(moved) <= 1.5


@needs_dataset
def test_explanations_are_coherent_and_redaction_hides_points():
    for fs, ts in _summaries():
        s, c, f = _score(fs, ts)
        if s is None:
            continue
        factors = ai_engine.explain_prediction(f)
        for factor in factors:
            if factor.contribution is None:
                assert factor.impact == "neutral"
            else:
                assert (factor.contribution > 0) == (factor.impact == "positive") or factor.contribution == 0
        result = ScoreResult(user_id=fs.user_id, score_id=fs.user_id, financial_score=s, data_confidence=c,
                             available_monthly_cashflow_millimes=f.available_monthly_cashflow_millimes,
                             estimated_default_probability=None, model_version=ai_engine.MODEL_VERSION,
                             factors=factors, status="SIMULATED", calculated_at=fs.calculated_at,
                             is_simulation=True, is_mock=True)
        assert all(x.contribution is None and "pts" not in x.explanation for x in redact(result).factors)
