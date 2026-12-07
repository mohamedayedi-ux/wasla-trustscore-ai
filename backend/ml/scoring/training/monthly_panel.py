"""Monthly synthetic panel 2024-2026 and seasonal validation — SYNTHETIC, NOT REAL DATA.

Grounded on Tunisian references where they exist (CONCEPTION §6.3): official Hijri dates
2024-2026 (Mufti), INS inflation (7.0 % 2024, 5.3 % 2025, ≈5.5 % 2026), SMIG 2026, sheep and
school-start costs, sector seasons. Everything else is a labelled hypothesis.

Data-generating process (seeded):
- 7 profiles × N clients; each client follows its profile calendar with an individual
  amplitude (0.5-1.5 × the profile seasonality) and individual noise (irregularity).
- Business costs: 70 % variable with sales, 30 % on the purchase calendar (hypothesis).
- Expenses grow with INS inflation; incomes grow 4 %/year (hypothesis: real squeeze).
- One-off cash-outs: Aïd el-Adha sheep (60 % of non-breeder households), school start.
- Loans: 1.5 months of observed income (students 0.5), 12 months at 25.7 %, granted in January.
  A savings buffer absorbs shortfalls; DEFAULT = arrears ≥ one installment for 30 days (PAR30),
  plus a small willingness hazard higher for irregular payers.
- Two cohorts: observe 2024 → loan 2025 (TRAIN); observe 2025 → loan 2026 (TEST, out of time).

Measured (seasonal_panel_report.json):
 1. Default rate with fixed annuity vs v3 seasonal schedule, per profile.
 2. Raw vs seasonal-corrected stability: AUC and score gap of seasonal profiles at equal risk.
 3. Seasonal indices estimated back from the series (ratio to centred 2×12 moving average)
    vs configured calendars; Ramadan household-expense multiplier estimated vs config.
 4. Out-of-time validation (train 2025 cohort, test 2026 cohort) + PSI/CSI monitoring.

Run from backend/:  python ml/scoring/training/monthly_panel.py
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import UUID

import numpy as np

BACKEND = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BACKEND))

from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.metrics import roc_auc_score  # noqa: E402

from app.modules.scoring import ai_engine as engine  # noqa: E402
from app.modules.scoring import seasonal_calendar as sc  # noqa: E402
from app.modules.scoring import seasonal_capacity as cap  # noqa: E402
from app.modules.scoring.affordability import installment as annuity  # noqa: E402
from app.modules.scoring.profiles import detect_profile  # noqa: E402
from app.shared.contracts import FinancialSummary  # noqa: E402

_spec = importlib.util.spec_from_file_location("monitoring", BACKEND / "ml" / "scoring" / "monitoring.py")
monitoring = importlib.util.module_from_spec(_spec)
sys.modules["monitoring"] = monitoring
_spec.loader.exec_module(monitoring)

SEED = 20261205
OUT = BACKEND / "ml" / "scoring" / "evaluation" / "seasonal_panel_report.json"
YEARS = (2024, 2025, 2026)
RATE, TERM = 0.257, 12
# profile key -> (sector text, median income DT, lognormal sigma)  [hypotheses]
PROFILES = {
    "artisanat_tourisme": ("artisanat", 1500, 0.45),
    "oleiculture": ("olives", 1700, 0.50),
    "sante": ("infirmière", 1800, 0.35),
    "commerce_habillement": ("habillement", 1600, 0.45),
    "elevage_ovin": ("élevage", 1400, 0.50),
    "salarie": ("salarié", 950, 0.30),
    "etudiant": ("étudiant", 180, 0.40),
}
INCOME_GROWTH = 0.04  # hypothesis


def price_index(year: int) -> float:
    infl = sc.config()["macro"]["inflation"]
    idx = 1.0
    for y in range(2025, year + 1):
        idx *= 1 + infl[str(y - 1)] if y > 2024 else 1.0
    return idx


def ramadan_share(year: int, month: int) -> float:
    w = sc.hijri_windows(year).get("ramadan")
    return 0.0 if w is None else sc.month_day_shares(w.start, w.end, year)[month - 1]


def generate(n_per_profile: int = 700, seed: int = SEED) -> list[dict]:
    rng = np.random.default_rng(seed)
    oneoff = sc.config()["one_off_expenses"]
    smig = sc.params()["smig_monthly_millimes"]
    clients = []
    for key, (sector, median, sigma) in PROFILES.items():
        for _ in range(n_per_profile):
            income0 = rng.lognormal(np.log(median), sigma) * 1000
            if key == "salarie":
                income0 = max(income0, 0.95 * smig)
            amplitude = rng.uniform(0.5, 1.5)
            noise_sd = rng.uniform(0.03, 0.08) if key == "salarie" else rng.uniform(0.05, 0.35)
            business_share = 0.0 if key in ("salarie", "etudiant") else rng.beta(4, 6)
            if key == "salarie":
                personal0 = income0 * rng.uniform(0.45, 0.65)
            elif key == "etudiant":
                personal0 = income0 * rng.uniform(1.0, 1.6)  # covered by family transfers
            else:
                personal0 = income0 * rng.beta(3, 9)
            # Family transfers: real cash that helps repay, NEVER admissible income for scoring.
            transfers = rng.uniform(150, 300) * 1000 if key == "etudiant" else 0.0
            debt = income0 * rng.beta(2, 9) if rng.random() < 0.35 else 0.0
            sheep = key != "elevage_ovin" and key != "etudiant" and rng.random() < 0.6
            pupils = 0 if key == "etudiant" else int(min(3, rng.poisson(0.9)))
            verified = float(np.clip(rng.beta(2, 3), 0, 1))
            series = []
            for year in YEARS:
                cal = sc.year_calendar(key, year)
                hh = sc.year_calendar(key, year).household
                growth = (1 + INCOME_GROWTH) ** (year - 2024)
                prices = price_index(year)
                ind = np.array([1 + amplitude * (c - 1) for c in cal.income])
                ind = ind * 12 / ind.sum()
                one_offs = sc.one_off_expenses(year, sheep, pupils)
                for m in range(12):
                    inc = income0 * growth * ind[m] * rng.lognormal(0, noise_sd)
                    # 70 % variable costs (materials sold follow sales), 30 % on the purchase calendar.
                    bus = business_share * (0.7 * inc + 0.3 * income0 * growth * cal.business[m]) * rng.lognormal(0, 0.05)
                    per = personal0 * prices * hh[m] * rng.lognormal(0, 0.05)
                    series.append({"year": year, "month": m + 1, "income": inc, "business": bus,
                                   "personal": per, "one_off": one_offs[m] * prices, "debt": debt,
                                   "transfers": transfers})
            clients.append({"key": key, "sector": sector, "noise_sd": noise_sd, "verified": verified,
                            "savings0": rng.exponential(1.0) * (personal0 + income0 * 0.2), "series": series})
    return clients


def _year_rows(client: dict, year: int) -> list[dict]:
    return [r for r in client["series"] if r["year"] == year]


def observe(client: dict, year: int) -> tuple[FinancialSummary, list[int], float]:
    rows = _year_rows(client, year)
    inc = [r["income"] for r in rows]
    cash = [_cash(r) - r["one_off"] for r in rows]
    mean_inc = float(np.mean(inc))
    raw_stability = float(max(0.0, 1 - np.std(inc) / mean_inc)) if mean_inc > 0 else None
    regularity = float(np.mean([c >= 0 for c in cash]))
    savings = max(0.0, client["savings0"] + sum(min(c, 0) * 0 + c * 0.1 for c in cash))
    fs = FinancialSummary(
        user_id=UUID(int=0), period_months=12,
        monthly_income_millimes=int(mean_inc),
        monthly_business_expenses_millimes=int(np.mean([r["business"] for r in rows])),
        monthly_personal_expenses_millimes=int(np.mean([r["personal"] + r["one_off"] for r in rows])),
        existing_monthly_debt_millimes=int(rows[0]["debt"]),
        savings_millimes=int(savings), income_stability=round(raw_stability, 4),
        payment_regularity=round(regularity, 4), verified_transactions_ratio=round(client["verified"], 4),
        transaction_count=48, calculated_at=datetime(year, 12, 31, tzinfo=timezone.utc), is_mock=True,
    )
    return fs, [int(v) for v in inc], savings


def _cash(r: dict) -> float:
    return r["income"] + r["transfers"] - r["business"] - r["personal"] - r["debt"]


def simulate_loan(client: dict, year: int, dues: list[int], savings: float, rng) -> int:
    """1 if the loan defaults: unpaid ≥ 30 days (PAR30) or willingness hazard.

    Households behave realistically (hypotheses): they cut up to 20 % of personal spending in a
    bad month before missing an installment, and they spread one-off costs (sheep, school start)
    over the 3 preceding months when they can.
    """
    rows = _year_rows(client, year)
    one_offs = [r["one_off"] for r in rows]
    spread = [0.0] * 12
    for m, amount in enumerate(one_offs):
        if amount:
            months = [k for k in range(max(0, m - 3), m + 1)]
            for k in months:
                spread[k] += amount / len(months)
    balance, unpaid_months = savings, 0
    hazard = 0.0005 + 0.006 * client["noise_sd"]
    for r, due, one_off in zip(rows, dues, spread):
        cash = _cash(r) - one_off
        if cash + balance < due:
            cash += min(0.2 * r["personal"], due - cash - balance)  # consumption smoothing
        balance += cash - due
        if balance < 0:
            unpaid_months += 1
            if unpaid_months >= 2 or -balance >= 2 * due:  # unpaid ≥ 30 days
                return 1
        else:
            unpaid_months = 0
        if rng.random() < hazard:
            return 1
    return 0


def seasonal_dues(fs: FinancialSummary, key: str, sector: str, year: int, total: int, floor: int) -> list[int]:
    profile = detect_profile(fs, sector)
    months = cap.project(fs, profile, year, 1, TERM)
    return cap.schedule_for(total, [m.capacity for m in months], floor, profile.calendar_key).installments


def estimate_indices(clients: list[dict], key: str) -> list[float]:
    """Classical ratio to centred 2×12 moving average, averaged by calendar month, Σ = 12."""
    ratios = {m: [] for m in range(1, 13)}
    for c in clients:
        if c["key"] != key:
            continue
        inc = np.array([r["income"] for r in c["series"]])
        ma = np.convolve(inc, np.r_[0.5, np.ones(11), 0.5] / 12, mode="valid")  # length n-12
        for i, value in enumerate(ma):
            row = c["series"][i + 6]
            if value > 0:
                ratios[row["month"]].append(inc[i + 6] / value)
    idx = np.array([np.median(ratios[m]) for m in range(1, 13)])
    return list(np.round(idx * 12 / idx.sum(), 3))


def estimate_ramadan_multiplier(clients: list[dict]) -> float:
    """OLS of household spending ratio on the share of the month in Ramadan."""
    xs, ys = [], []
    base = sc.config()["household"]["values"]
    for c in clients:
        if c["key"] == "etudiant":  # students have their own household calendar
            continue
        for year in YEARS:
            rows = _year_rows(c, year)
            mean = np.mean([r["personal"] / base[r["month"] - 1] for r in rows])
            for r in rows:
                xs.append(ramadan_share(year, r["month"]))
                ys.append(r["personal"] / base[r["month"] - 1] / mean)
    x, y = np.array(xs), np.array(ys)
    slope = np.cov(x, y)[0, 1] / np.var(x)
    return round(1 + slope, 3)


def evaluate(clients: list[dict]) -> dict:
    rng = np.random.default_rng(SEED + 1)
    rows = {"train": [], "test": []}
    for c in clients:
        for cohort, obs_year in (("train", 2024), ("test", 2025)):
            fs, series, savings = observe(c, obs_year)
            loan_year = obs_year + 1
            factor = 0.5 if c["key"] == "etudiant" else 1.5
            amount = int(fs.monthly_income_millimes * factor) // 1000 * 1000
            if amount <= 0:
                continue
            ann = annuity(amount, TERM, RATE)
            fixed = [ann] * TERM
            seasonal = seasonal_dues(fs, c["key"], c["sector"], loan_year, ann * TERM, int(ann * 0.25))
            seed_state = rng.integers(1 << 31)
            d_fixed = simulate_loan(c, loan_year, fixed, savings, np.random.default_rng(seed_state))
            d_seasonal = simulate_loan(c, loan_year, seasonal, savings, np.random.default_rng(seed_state))
            cal_key = detect_profile(fs, c["sector"]).calendar_key
            s_stab = engine.seasonal_stability(series, cal_key, obs_year, 1)
            raw_f = engine.extract_features(fs)
            sea_f = engine.extract_features(fs, None, seasonal_income_stability=s_stab)
            rows[cohort].append({
                "key": c["key"], "default_fixed": d_fixed, "default_seasonal": d_seasonal,
                "score_raw": engine.predict_credit_score(raw_f), "score_seasonal": engine.predict_credit_score(sea_f),
                "sub_raw": [raw_f.sub_scores[k] for k in engine.WEIGHTS],
                "sub_seasonal": [sea_f.sub_scores[k] for k in engine.WEIGHTS],
                "stability_raw": fs.income_stability, "stability_seasonal": s_stab,
                "margin": raw_f.cashflow_margin,
                "orientation_ok": engine.predict_credit_score(sea_f) is not None
                and engine.predict_credit_score(sea_f) >= 60
                and engine.confidence_level(engine.calculate_data_confidence(fs, None)) != "faible",
            })

    out: dict = {"disclaimer": "SYNTHETIC DATA ONLY — documented hypotheses, Tunisian references where available.",
                 "clients": len(clients), "cohorts": {k: len(v) for k, v in rows.items()}}

    # 1. Fixed vs seasonal schedule default rates
    per_profile = {}
    for key in PROFILES:
        r = [x for x in rows["test"] + rows["train"] if x["key"] == key]
        fixed = np.mean([x["default_fixed"] for x in r])
        seas = np.mean([x["default_seasonal"] for x in r])
        per_profile[key] = {"loans": len(r), "default_fixed": round(float(fixed), 4),
                            "default_seasonal": round(float(seas), 4),
                            "relative_reduction": round(float((fixed - seas) / fixed), 4) if fixed else None}
    out["fixed_vs_seasonal_schedule"] = per_profile
    # Portfolio view: only loans the v3 grid would orient favorably (band A/B, confidence not low).
    approved = {}
    for key in PROFILES:
        r = [x for x in rows["test"] + rows["train"] if x["key"] == key and x["orientation_ok"]]
        if r:
            approved[key] = {"approved_share": round(len(r) / len([x for x in rows["test"] + rows["train"] if x["key"] == key]), 4),
                             "default_fixed": round(float(np.mean([x["default_fixed"] for x in r])), 4),
                             "default_seasonal": round(float(np.mean([x["default_seasonal"] for x in r])), 4)}
    out["approved_portfolio"] = approved

    # 2. Raw vs seasonal stability.
    #    Status quo lends with a FIXED annuity; v3 lends with the SEASONAL schedule. Each stability
    #    measure is judged on the outcome of the product it is designed for.
    test = [x for x in rows["test"] if x["score_raw"] is not None and x["score_seasonal"] is not None]
    seasonal_keys = {"artisanat_tourisme", "oleiculture", "elevage_ovin", "commerce_habillement", "sante"}

    def auc(outcome, field):
        y = np.array([x[outcome] for x in test])
        return round(float(roc_auc_score(y, -np.array([x[field] for x in test]))), 4)

    def calibration_by_group(field, outcome):
        """Observed default by score band for seasonal vs flat-income profiles (equal-risk check)."""
        bands = [(0, 60), (60, 70), (70, 80), (80, 101)]
        table = {}
        for lo, hi in bands:
            cell = {}
            for name, keys in (("seasonal", seasonal_keys), ("flat", set(PROFILES) - seasonal_keys)):
                r = [x for x in test if x["key"] in keys and lo <= x[field] < hi]
                cell[name] = {"n": len(r), "default_rate": round(float(np.mean([x[outcome] for x in r])), 4) if r else None}
            table[f"{lo}-{hi - 1 if hi == 101 else hi}"] = cell
        return table

    out["stability_measure"] = {
        "status_quo_fixed_annuity": {
            "auc_score_raw_stability": auc("default_fixed", "score_raw"),
            "auc_score_seasonal_stability": auc("default_fixed", "score_seasonal"),
        },
        "v3_seasonal_schedule": {
            "auc_score_raw_stability": auc("default_seasonal", "score_raw"),
            "auc_score_seasonal_stability": auc("default_seasonal", "score_seasonal"),
            "calibration_raw_stability": calibration_by_group("score_raw", "default_seasonal"),
            "calibration_seasonal_stability": calibration_by_group("score_seasonal", "default_seasonal"),
        },
        "mean_score": {
            "raw": {g: round(float(np.mean([x["score_raw"] for x in test if (x["key"] in seasonal_keys) == (g == "seasonal")])), 2) for g in ("seasonal", "flat")},
            "seasonal": {g: round(float(np.mean([x["score_seasonal"] for x in test if (x["key"] in seasonal_keys) == (g == "seasonal")])), 2) for g in ("seasonal", "flat")},
        },
    }
    y = np.array([x["default_seasonal"] for x in test])

    # 3. Calibration from data
    calib = {}
    for key in ("artisanat_tourisme", "oleiculture", "sante", "commerce_habillement"):
        est = estimate_indices(clients, key)
        cfg = sc.config()["calendars"][key]["income"]
        calib[key] = {"estimated": est, "configured": cfg,
                      "mean_abs_error": round(float(np.mean(np.abs(np.array(est) - np.array(cfg)))), 3)}
    out["calibration_from_series"] = {
        "seasonal_indices": calib,
        "ramadan_household_multiplier": {
            "estimated": estimate_ramadan_multiplier(clients),
            "configured_ramadan_alone": 1.10,
            "configured_with_aid_fitr_overlap": round(1.10 * (1 + 0.10 * 21 / 30), 3),
            "note": "La préparation de l'Aïd el-Fitr (×1,10 sur 21 jours) chevauche la fin du Ramadan.",
        },
    }

    # 4. Out-of-time validation + monitoring
    def matrix(rs, field):
        return np.array([[0.5 if v is None else v for v in x[field]] for x in rs])

    train = [x for x in rows["train"] if x["score_seasonal"] is not None]
    lr = LogisticRegression(max_iter=2000).fit(matrix(train, "sub_seasonal"), [x["default_seasonal"] for x in train])
    p_test = lr.predict_proba(matrix(test, "sub_seasonal"))[:, 1]
    out["out_of_time"] = {
        "train_cohort": "observation 2024 → prêt 2025", "test_cohort": "observation 2025 → prêt 2026",
        "auc_logistic_oot": round(float(roc_auc_score(y, p_test)), 4),
        "auc_expert_grid_oot": out["stability_measure"]["v3_seasonal_schedule"]["auc_score_seasonal_stability"],
        "outcome": "défaut avec l'échéancier saisonnier v3",
        "default_rate_train": round(float(np.mean([x["default_seasonal"] for x in train])), 4),
        "default_rate_test": round(float(np.mean(y)), 4),
    }
    ref = {"score": [x["score_seasonal"] for x in train],
           "characteristics": {"cashflow_margin": [x["margin"] for x in train],
                               "income_stability": [x["stability_seasonal"] for x in train]}}
    new = {"score": [x["score_seasonal"] for x in test],
           "characteristics": {"cashflow_margin": [x["margin"] for x in test],
                               "income_stability": [x["stability_seasonal"] for x in test]}}
    out["monitoring_train_vs_test"] = monitoring.report(ref, new)
    out["generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return out


def main() -> dict:
    report = evaluate(generate())
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    print(json.dumps(main(), indent=1, ensure_ascii=False))
