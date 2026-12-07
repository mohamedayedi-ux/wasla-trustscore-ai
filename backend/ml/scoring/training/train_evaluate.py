"""Offline validation of TrustScore on SYNTHETIC data (sprint S5c).

Run from backend/ (needs requirements-ai.txt, not needed at runtime):
    python ml/scoring/training/train_evaluate.py

Compares, on a held-out test split:
  0. statistical scorecard (Siddiqi: WoE bins, IV, logistic, PDO scaling) — the
     recalibration path once real partner-institution defaults exist
  1. production expert grid (current version)
  2. ablation: same engine with the v1.2 declared-income haircut
  3. logistic regression on the 7 sub-scores (+ missing indicators)
  4. XGBoost with monotone constraints on the same inputs
Reports discrimination (AUC, Gini, KS), calibration (Brier, deciles), stability
(PSI train vs test), SHAP global importance, data-driven weights vs hand weights,
and a fairness audit by gender and region (gender/region are never features).

Outputs: ml/scoring/evaluation/report.json and REPORT.md, and
ml/scoring/artifacts/logistic_challenger.json (small, human-readable).
ALL METRICS DESCRIBE SYNTHETIC DATA. THEY ARE NOT EVIDENCE ABOUT REAL BORROWERS.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import numpy as np
import pandas as pd

BACKEND = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sklearn.isotonic import IsotonicRegression  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.metrics import brier_score_loss, roc_auc_score, roc_curve  # noqa: E402
from sklearn.model_selection import train_test_split  # noqa: E402
from xgboost import XGBClassifier  # noqa: E402
import shap  # noqa: E402

from app.modules.scoring import ai_engine as engine  # noqa: E402
from app.shared.contracts import FinancialSummary  # noqa: E402
from synthetic_data import SEED, generate  # noqa: E402

OUT = BACKEND / "ml" / "scoring" / "evaluation"
ART = BACKEND / "ml" / "scoring" / "artifacts"
KEYS = list(engine.WEIGHTS)
FAVORABLE = 60  # bands A/B
DUMMY = UUID(int=0)
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


class _Profile:
    def __init__(self, sector):
        self.sector = sector


def _summary(row) -> FinancialSummary:
    def opt(v):
        return None if v is None or (isinstance(v, float) and np.isnan(v)) else v

    return FinancialSummary(
        user_id=DUMMY,
        period_months=int(row.period_months),
        monthly_income_millimes=int(row.monthly_income_millimes),
        monthly_business_expenses_millimes=int(row.monthly_business_expenses_millimes),
        monthly_personal_expenses_millimes=int(row.monthly_personal_expenses_millimes),
        existing_monthly_debt_millimes=None if opt(row.existing_monthly_debt_millimes) is None else int(row.existing_monthly_debt_millimes),
        savings_millimes=None if opt(row.savings_millimes) is None else int(row.savings_millimes),
        income_stability=opt(row.income_stability),
        payment_regularity=opt(row.payment_regularity),
        verified_transactions_ratio=opt(row.verified_transactions_ratio),
        transaction_count=int(row.transaction_count),
        calculated_at=NOW,
        is_mock=True,
    )


def featurize(df: pd.DataFrame, haircut: float = engine.DECLARED_INCOME_WEIGHT):
    """Engine score + sub-scores for every row (same code path as production)."""
    original = engine.DECLARED_INCOME_WEIGHT
    engine.DECLARED_INCOME_WEIGHT = haircut
    try:
        scores, subs = [], []
        for row in df.itertuples(index=False):
            f = engine.extract_features(_summary(row), _Profile(row.sector))
            scores.append(engine.predict_credit_score(f))
            subs.append(f.sub_scores)
    finally:
        engine.DECLARED_INCOME_WEIGHT = original
    x = pd.DataFrame(subs)[KEYS].astype(float)
    for k in KEYS:
        x[f"{k}_missing"] = x[k].isna().astype(int)
        x[k] = x[k].fillna(0.5)  # neutral, mirrors "missing is not zero"
    return np.array(scores, dtype=float), x


RAW = {
    "cashflow_margin": "cashflow_margin",
    "debt_burden": "debt_service_ratio",
    "savings_buffer": "savings_months",
    "income_stability": "income_stability",
    "payment_regularity": "payment_regularity",
    "history_months": "period_months",
    "history_transactions": "transaction_count",
}
PDO, BASE_SCORE, BASE_ODDS = 20, 600, 50  # 600 points = 50:1 good:bad odds; +20 pts doubles odds


def raw_features(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for row in df.itertuples(index=False):
        f = engine.extract_features(_summary(row), _Profile(row.sector))
        rows.append({name: getattr(f, attr) for name, attr in RAW.items()})
    return pd.DataFrame(rows).astype(float)


def woe_bins(x: pd.Series, y: np.ndarray, n_bins: int = 5):
    """Quantile bins + a dedicated MISSING bin; WoE = ln(%good / %bad), smoothed."""
    edges = np.unique(np.nanquantile(x, np.linspace(0, 1, n_bins + 1)))
    edges[0], edges[-1] = -np.inf, np.inf
    labels = pd.cut(x, edges, include_lowest=True).astype(str).where(x.notna(), "MISSING")
    good_total, bad_total = (y == 0).sum(), (y == 1).sum()
    table = {}
    for label in labels.unique():
        mask = (labels == label).to_numpy()
        good = (y[mask] == 0).sum() + 0.5
        bad = (y[mask] == 1).sum() + 0.5
        pg, pb = good / good_total, bad / bad_total
        table[label] = {"n": int(mask.sum()), "bad_rate": round(float(y[mask].mean()), 4),
                        "woe": float(np.log(pg / pb)), "iv": float((pg - pb) * np.log(pg / pb))}
    return edges, table


def apply_woe(x: pd.Series, edges, table) -> np.ndarray:
    labels = pd.cut(x, edges, include_lowest=True).astype(str).where(x.notna(), "MISSING")
    return labels.map(lambda l: table.get(l, {"woe": 0.0})["woe"]).to_numpy(dtype=float)


def statistical_scorecard(train, y_tr, test, y_te):
    """Siddiqi-style scorecard: WoE binning, IV screening, logistic, PDO scaling."""
    r_tr, r_te = raw_features(train), raw_features(test)
    bins, iv = {}, {}
    for col in r_tr.columns:
        bins[col] = woe_bins(r_tr[col], y_tr)
        iv[col] = round(sum(b["iv"] for b in bins[col][1].values()), 4)
    kept = [c for c in r_tr.columns if iv[c] >= 0.02]  # IV < 0.02: unpredictive
    w_tr = pd.DataFrame({c: apply_woe(r_tr[c], *bins[c]) for c in kept})
    w_te = pd.DataFrame({c: apply_woe(r_te[c], *bins[c]) for c in kept})
    # Model P(good): WoE = ln(%good/%bad), so coefficients come out positive.
    lr = LogisticRegression(max_iter=2000).fit(w_tr, 1 - y_tr)
    factor = PDO / np.log(2)
    offset = BASE_SCORE - factor * np.log(BASE_ODDS)
    n = len(kept)
    points = {}
    for i, c in enumerate(kept):
        beta = lr.coef_[0][i]
        points[c] = {
            label: round(float((beta * b["woe"] + lr.intercept_[0] / n) * factor + offset / n), 1)
            for label, b in bins[c][1].items()
        }
    score_te = offset + factor * (lr.intercept_[0] + w_te.to_numpy() @ lr.coef_[0])
    return {
        "method": f"WoE quantile bins + MISSING bin, IV >= 0.02, logistic, PDO={PDO}, {BASE_SCORE} pts at {BASE_ODDS}:1",
        "information_value": dict(sorted(iv.items(), key=lambda t: -t[1])),
        "kept_characteristics": kept,
        "coefficients_all_positive": bool((lr.coef_[0] > 0).all()),
        "test_metrics": metrics(y_te, -score_te),
        "points_table": points,
    }


def ks(y, p):
    fpr, tpr, _ = roc_curve(y, p)
    return float(np.max(tpr - fpr))


def psi(expected, actual, bins=10):
    edges = np.unique(np.quantile(expected, np.linspace(0, 1, bins + 1)))
    e = np.histogram(expected, edges)[0] / len(expected)
    a = np.histogram(actual, edges)[0] / len(actual)
    e, a = np.clip(e, 1e-6, None), np.clip(a, 1e-6, None)
    return float(np.sum((a - e) * np.log(a / e)))


def deciles(y, p):
    q = pd.qcut(pd.Series(p).rank(method="first"), 10, labels=False)
    t = pd.DataFrame({"y": y, "p": p, "q": q}).groupby("q").agg(predicted=("p", "mean"), observed=("y", "mean"), n=("y", "size"))
    return [{k: round(float(v), 4) if k != "n" else int(v) for k, v in r.items()} for r in t.to_dict("records")]


def metrics(y, risk, prob=None):
    out = {"auc": round(float(roc_auc_score(y, risk)), 4)}
    out["gini"] = round(2 * out["auc"] - 1, 4)
    out["ks"] = round(ks(y, risk), 4)
    if prob is not None:
        out["brier"] = round(float(brier_score_loss(y, prob)), 4)
        out["calibration_deciles"] = deciles(y, prob)
    return out


def fairness(test: pd.DataFrame, score, y):
    report = {}
    for attr in ("gender", "region"):
        groups = {}
        for g, idx in test.groupby(attr).groups.items():
            m = test.index.get_indexer(idx)
            s, yy = score[m], y[m]
            valid = ~np.isnan(s)
            groups[g] = {
                "n": int(len(m)),
                "observed_default_rate": round(float(yy.mean()), 4),
                "mean_score": round(float(np.nanmean(s)), 2),
                "favorable_rate": round(float((s[valid] >= FAVORABLE).mean()), 4),
                "auc": round(float(roc_auc_score(yy[valid], -s[valid])), 4),
            }
        rates = [v["favorable_rate"] for v in groups.values()]
        report[attr] = {
            "groups": groups,
            "disparate_impact_ratio": round(min(rates) / max(rates), 4),
            "passes_four_fifths_rule": min(rates) / max(rates) >= 0.8,
        }
    return report


def ablation(test: pd.DataFrame, y):
    """Current engine (evidence only in confidence) vs re-adding the v1.2 income haircut.

    The v1.2 variants with the 'verified share' criterion are recorded in REPORT.md §5
    (git history of report.json); v1.3 removed that criterion from the engine.
    """
    female = (test.gender == "F").to_numpy()
    rural = (test.region == "rural").to_numpy()
    inflators = test.inflator.to_numpy() == 1
    rows = {}
    for name, haircut in [("current_engine", engine.DECLARED_INCOME_WEIGHT), ("current_plus_haircut_0_8", 0.8)]:
        s, _ = featurize(test, haircut=haircut)
        ok = ~np.isnan(s)

        def fav(mask):
            return float((s[mask & ok] >= FAVORABLE).mean())

        rows[name] = {
            "auc": round(float(roc_auc_score(y[ok], -s[ok])), 4),
            "mean_score_gap_men_minus_women": round(float(np.nanmean(s[~female]) - np.nanmean(s[female])), 2),
            "disparate_impact_gender": round(min(fav(female), fav(~female)) / max(fav(female), fav(~female)), 4),
            "disparate_impact_region": round(min(fav(rural), fav(~rural)) / max(fav(rural), fav(~rural)), 4),
            "inflator_score_premium": round(float(np.nanmean(s[inflators]) - np.nanmean(s)), 2),
        }
    return rows


def main():
    df = generate()
    train, test = train_test_split(df, test_size=0.3, random_state=SEED, stratify=df.default_12m)
    train, test = train.reset_index(drop=True), test.reset_index(drop=True)
    y_tr, y_te = train.default_12m.to_numpy(), test.default_12m.to_numpy()

    s_tr, x_tr = featurize(train)
    s_te, x_te = featurize(test)
    scored = ~np.isnan(s_te)

    # 1-2. Rules engine (risk = -score). Isotonic map score -> PD for calibration only.
    iso = IsotonicRegression(out_of_bounds="clip", increasing=False).fit(s_tr[~np.isnan(s_tr)], y_tr[~np.isnan(s_tr)])
    rules = metrics(y_te[scored], -s_te[scored], iso.predict(s_te[scored]))
    inflators = test.inflator.to_numpy() == 1
    gaming = {
        "inflators_in_test": int(inflators.sum()),
        "inflator_default_rate": round(float(y_te[inflators].mean()), 4),
        "inflator_score_premium": round(float(np.nanmean(s_te[inflators]) - np.nanmean(s_te)), 2),
        "note": "Inflators gain points: declared-data fraud must be caught by alerts W8-W10, "
        "evidence-weighted confidence and human review, not by a blanket haircut.",
    }

    # 3. Logistic regression challenger.
    lr = LogisticRegression(max_iter=2000, C=1.0).fit(x_tr, y_tr)
    p_lr = lr.predict_proba(x_te)[:, 1]
    lr_metrics = metrics(y_te, p_lr, p_lr)
    coefs = dict(zip(x_tr.columns, lr.coef_[0]))
    protective = {k: max(0.0, -coefs[k]) for k in KEYS}  # higher sub-score -> lower risk
    total = sum(protective.values()) or 1
    learned_weights = {k: round(100 * v / total, 1) for k, v in protective.items()}

    # 4. XGBoost, monotone: every sub-score can only lower risk.
    mono = tuple([-1] * len(KEYS) + [0] * len(KEYS))
    xgb = XGBClassifier(
        n_estimators=300, max_depth=3, learning_rate=0.05, subsample=0.8,
        colsample_bytree=0.8, monotone_constraints=mono, eval_metric="logloss",
        random_state=SEED, n_jobs=4,
    ).fit(x_tr, y_tr)
    p_xgb = xgb.predict_proba(x_te)[:, 1]
    xgb_metrics = metrics(y_te, p_xgb, p_xgb)
    sv = shap.TreeExplainer(xgb).shap_values(x_te)
    shap_importance = dict(
        sorted(((c, round(float(np.abs(sv[:, i]).mean()), 4)) for i, c in enumerate(x_te.columns)), key=lambda t: -t[1])
    )

    report = {
        "disclaimer": "SYNTHETIC DATA ONLY. Metrics describe the documented simulation, not real borrowers.",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "engine_version": engine.MODEL_VERSION,
        "dataset": {"rows": len(df), "train": len(train), "test": len(test), "seed": SEED,
                     "default_rate": round(float(df.default_12m.mean()), 4)},
        "coverage": {"scored_share_test": round(float(scored.mean()), 4)},
        "models": {
            "rules_engine": rules,
            "logistic_regression": lr_metrics,
            "xgboost_monotone": xgb_metrics,
        },
        "anti_gaming": gaming,
        "stability_psi_rules_train_vs_test": round(psi(s_tr[~np.isnan(s_tr)], s_te[scored]), 4),
        "weights": {"hand": engine.WEIGHTS, "learned_from_logistic": learned_weights},
        "statistical_scorecard": statistical_scorecard(train, y_tr, test, y_te),
        "shap_xgboost_mean_abs": shap_importance,
        "fairness_rules_engine": fairness(test, s_te, y_te),
        "ablation_evidence_rules": ablation(test, y_te),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    ART.mkdir(parents=True, exist_ok=True)
    (ART / "logistic_challenger.json").write_text(
        json.dumps(
            {"disclaimer": report["disclaimer"], "features": list(x_tr.columns),
             "coefficients": {k: round(float(v), 6) for k, v in coefs.items()},
             "intercept": round(float(lr.intercept_[0]), 6), "trained_on_seed": SEED},
            indent=2, ensure_ascii=False,
        ) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({k: report[k] for k in ("models", "statistical_scorecard", "fairness_rules_engine", "ablation_evidence_rules")}, indent=1, ensure_ascii=False)[:6000])


if __name__ == "__main__":
    main()
