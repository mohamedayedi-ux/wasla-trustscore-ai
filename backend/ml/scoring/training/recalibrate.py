"""Recalibration pipeline for REAL data — produces a proposal, never applies it (governance).

Input: a CSV export (one row per granted loan) with the FinancialSummary fields observed before
the loan, the client's sector, a cohort label (e.g. origination year), the 12-month outcome
`default_12m` (1 = ≥ 30 days past due), and optionally `gender`, `region` (audit only) and
`m_1`..`m_12` (monthly income of the observation year, for seasonal indices).

    python ml/scoring/training/recalibrate.py --input export.csv
    python ml/scoring/training/recalibrate.py --synthetic        # demonstration on the panel

Steps: data quality → out-of-time split → expert grid and WoE scorecard metrics → PD by band
(Wilson 95 % CI) and calibration check → PSI → fairness → calibration by profile group →
seasonal indices re-estimated → acceptance GATES → GO / NO-GO.

Outputs: evaluation/recalibration_report.json and artifacts/candidate_config.json.
The runtime configuration is NEVER modified here: a committee validates the proposal, then sets
`pd_by_band` / `pd_validated` and the calendars in app/modules/scoring/config/seasonal.json.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

BACKEND = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.modules.scoring import ai_engine as engine  # noqa: E402
from app.modules.scoring import seasonal_calendar as sc  # noqa: E402
from app.modules.scoring.profiles import resolve_sector  # noqa: E402
from app.modules.scoring.stability import psi  # noqa: E402
from train_evaluate import _Profile, _summary, metrics, statistical_scorecard  # noqa: E402

OUT_REPORT = BACKEND / "ml" / "scoring" / "evaluation" / "recalibration_report.json"
OUT_CANDIDATE = BACKEND / "ml" / "scoring" / "artifacts" / "candidate_config.json"
REQUIRED = [
    "cohort", "sector", "period_months", "transaction_count", "monthly_income_millimes",
    "monthly_business_expenses_millimes", "monthly_personal_expenses_millimes",
    "existing_monthly_debt_millimes", "savings_millimes", "income_stability",
    "payment_regularity", "verified_transactions_ratio", "default_12m",
]
# Acceptance gates (pre-deployment; to be confirmed by the lender's risk committee).
GATES = {
    "min_rows": 1000,
    "min_defaults": 100,
    "min_oot_gini": 0.40,
    "max_psi": 0.10,
    "min_disparate_impact": 0.80,
    "max_band_calibration_error_abs": 0.02,
    "max_band_calibration_error_rel": 0.20,
    "max_profile_group_gap": 0.05,
}
SEASONAL_KEYS = {"artisanat_tourisme", "oleiculture", "elevage_ovin", "commerce_habillement", "sante",
                 "phoeniciculture", "librairie_fournitures", "alimentation_patisserie"}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4))


def quality(df: pd.DataFrame) -> dict:
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"colonnes manquantes : {missing}")
    money = [c for c in REQUIRED if c.endswith("_millimes")]
    return {
        "rows": int(len(df)),
        "defaults": int(df["default_12m"].sum()),
        "default_rate": round(float(df["default_12m"].mean()), 4),
        "cohorts": sorted(map(str, df["cohort"].unique())),
        "missing_share": {c: round(float(df[c].isna().mean()), 4) for c in REQUIRED if df[c].isna().any()},
        "negative_amounts": int(sum((pd.to_numeric(df[c], errors="coerce") < 0).sum() for c in money)),
        "invalid_labels": int((~df["default_12m"].isin([0, 1])).sum()),
    }


def calendar_key(sector) -> str:
    ptype, occ = resolve_sector(sector if isinstance(sector, str) else None)
    if occ:
        return occ
    return {"SALARIE": "salarie", "ETUDIANT": "etudiant", "SANS_EMPLOI": "sans_emploi"}.get(
        getattr(ptype, "value", ""), "commerce_general")


def expert_scores(df: pd.DataFrame) -> np.ndarray:
    out = []
    months = [f"m_{i}" for i in range(1, 13)]
    has_series = all(m in df.columns for m in months) and "obs_year" in df.columns
    for row in df.itertuples(index=False):
        fs = _summary(row)
        stab = None
        if has_series:
            series = [int(getattr(row, m)) for m in months]
            stab = engine.seasonal_stability(series, calendar_key(row.sector), int(row.obs_year), 1)
        f = engine.extract_features(fs, _Profile(row.sector), seasonal_income_stability=stab)
        out.append(engine.predict_credit_score(f))
    return np.array([np.nan if v is None else v for v in out], dtype=float)


def _upper(floor: float) -> float:
    """Upper bound of a band = the nearest higher floor (101 for the top band)."""
    return min((f for f, _c, _l in engine.BANDS if f > floor), default=101)


def pd_by_band(scores: np.ndarray, y: np.ndarray) -> dict:
    table = {}
    for floor, code, _label in engine.BANDS:
        upper = _upper(floor)
        mask = (scores >= floor) & (scores < upper)
        n, k = int(mask.sum()), int(y[mask].sum())
        table[code] = {"n": n, "defaults": k, "pd": round(k / n, 4) if n else None, "ci95": wilson(k, n)}
    return table


def calibration_check(table: dict, scores: np.ndarray, y: np.ndarray) -> dict:
    out = {}
    for floor, code, _ in engine.BANDS:
        upper = _upper(floor)
        mask = (scores >= floor) & (scores < upper)
        predicted = table[code]["pd"]
        if not mask.sum() or predicted is None:
            out[code] = {"ok": None}
            continue
        observed = float(y[mask].mean())
        tol = max(GATES["max_band_calibration_error_abs"], GATES["max_band_calibration_error_rel"] * predicted)
        out[code] = {"predicted": predicted, "observed": round(observed, 4), "ok": abs(observed - predicted) <= tol}
    return out


def disparate_impact(df: pd.DataFrame, scores: np.ndarray, column: str) -> float | None:
    if column not in df.columns:
        return None
    rates = []
    for _, idx in df.groupby(column).groups.items():
        m = df.index.get_indexer(idx)
        s = scores[m]
        s = s[~np.isnan(s)]
        if len(s):
            rates.append(float((s >= 60).mean()))
    return round(min(rates) / max(rates), 4) if len(rates) > 1 and max(rates) else None


def profile_group_gap(df: pd.DataFrame, scores: np.ndarray, y: np.ndarray) -> float | None:
    seasonal = np.array([calendar_key(s) in SEASONAL_KEYS for s in df["sector"]])
    gaps, weights = 0.0, 0
    for lo, hi in ((60, 70), (70, 80), (80, 101)):
        band = (scores >= lo) & (scores < hi)
        a, b = band & seasonal, band & ~seasonal
        if a.sum() and b.sum():
            n = int(band.sum())
            gaps += n * abs(float(y[a].mean()) - float(y[b].mean()))
            weights += n
    return round(gaps / weights, 4) if weights else None


def seasonal_indices(df: pd.DataFrame) -> dict:
    months = [f"m_{i}" for i in range(1, 13)]
    if not all(m in df.columns for m in months):
        return {}
    out = {}
    for key, group in df.groupby(df["sector"].map(calendar_key)):
        if key not in sc.config()["calendars"] or len(group) < 30:
            continue
        values = group[months].to_numpy(dtype=float)
        ratios = values / values.mean(axis=1, keepdims=True)
        idx = np.median(ratios, axis=0)
        idx = idx * 12 / idx.sum()
        # Compare with the full calendar of the observed years (base + Hijri layer), not the
        # base alone: for Hijri-driven profiles (livestock, pastry) the peak comes from the layer.
        if "obs_year" in group.columns:
            config = np.mean([sc.year_calendar(key, int(y)).income for y in group["obs_year"]], axis=0)
        else:
            config = np.array(sc.config()["calendars"][key]["income"])
        out[key] = {"estimated": [round(float(v), 3) for v in idx],
                    "configured": [round(float(v), 3) for v in config],
                    "mean_abs_error": round(float(np.mean(np.abs(idx - config))), 3),
                    "clients": int(len(group))}
    return out


def run(df: pd.DataFrame) -> dict:
    q = quality(df)
    cohorts = q["cohorts"]
    oot = len(cohorts) >= 2
    if oot:
        train = df[df["cohort"].astype(str) != cohorts[-1]].reset_index(drop=True)
        test = df[df["cohort"].astype(str) == cohorts[-1]].reset_index(drop=True)
    else:
        shuffled = df.sample(frac=1.0, random_state=20261205).reset_index(drop=True)
        cut = int(0.7 * len(shuffled))
        train, test = shuffled.iloc[:cut].reset_index(drop=True), shuffled.iloc[cut:].reset_index(drop=True)
    y_tr, y_te = train["default_12m"].to_numpy(), test["default_12m"].to_numpy()
    s_tr, s_te = expert_scores(train), expert_scores(test)
    ok_te = ~np.isnan(s_te)
    expert = metrics(y_te[ok_te], -s_te[ok_te])
    statistical = statistical_scorecard(train, y_tr, test, y_te)
    table = pd_by_band(s_tr, y_tr)
    calib = calibration_check(table, s_te, y_te)
    drift = psi(list(s_tr[~np.isnan(s_tr)]), list(s_te[ok_te]))
    di = {c: disparate_impact(test, s_te, c) for c in ("gender", "region")}
    group_gap = profile_group_gap(test, s_te, y_te)

    gates = {
        "min_rows": (q["rows"] >= GATES["min_rows"], q["rows"]),
        "min_defaults": (q["defaults"] >= GATES["min_defaults"], q["defaults"]),
        "data_quality": (q["negative_amounts"] == 0 and q["invalid_labels"] == 0,
                         {"negative_amounts": q["negative_amounts"], "invalid_labels": q["invalid_labels"]}),
        "out_of_time_split": (oot, cohorts),
        "min_oot_gini": (expert["gini"] >= GATES["min_oot_gini"], expert["gini"]),
        "max_psi": (drift < GATES["max_psi"], drift),
        "calibration_by_band": (all(v["ok"] is not False for v in calib.values()), calib),
        "profile_group_gap": (group_gap is None or group_gap <= GATES["max_profile_group_gap"], group_gap),
        "disparate_impact": (all(v is None or v >= GATES["min_disparate_impact"] for v in di.values()), di),
    }
    failed = [name for name, (passed, _) in gates.items() if not passed]
    decision = "GO (proposition à valider par le comité)" if not failed else "NO-GO"
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "engine_version": engine.MODEL_VERSION,
        "config_version": sc.config()["version"],
        "quality": q,
        "split": {"out_of_time": oot, "train_rows": len(train), "test_rows": len(test)},
        "expert_grid_test": expert,
        "statistical_scorecard_test": statistical["test_metrics"],
        "information_value": statistical["information_value"],
        "pd_by_band_train": table,
        "psi_train_test": drift,
        "disparate_impact": di,
        "profile_group_gap": group_gap,
        "seasonal_indices": seasonal_indices(df),
        "gates": {k: {"passed": bool(p), "value": v} for k, (p, v) in gates.items()},
        "thresholds": GATES,
        "decision": decision,
        "failed_gates": failed,
        "note": "Aucun paramètre n'est appliqué automatiquement : le comité valide, puis met à jour la configuration.",
    }
    candidate = {
        "based_on": report["generated_at"],
        "decision": decision,
        "pd_by_band": {k: v["pd"] for k, v in table.items()},
        "pd_validated": False,
        "seasonal_indices": {k: v["estimated"] for k, v in report["seasonal_indices"].items()},
        "statistical_points_table": statistical["points_table"],
    }
    return {"report": report, "candidate": candidate}


def synthetic_dataset() -> pd.DataFrame:
    """Loan-level export built from the synthetic monthly panel (demonstration only)."""
    import monthly_panel as mp

    rng = np.random.default_rng(mp.SEED + 2)
    rows = []
    for c in mp.generate():
        for obs in (2024, 2025):
            fs, series, savings = mp.observe(c, obs)
            amount = int(fs.monthly_income_millimes * (0.5 if c["key"] == "etudiant" else 1.5)) // 1000 * 1000
            if amount <= 0:
                continue
            ann = mp.annuity(amount, mp.TERM, mp.RATE)
            dues = mp.seasonal_dues(fs, c["key"], c["sector"], obs + 1, ann * mp.TERM, int(ann * 0.25))
            default = mp.simulate_loan(c, obs + 1, dues, savings, np.random.default_rng(rng.integers(1 << 31)))
            row = fs.model_dump(exclude={"user_id", "calculated_at", "is_mock"})
            row.update({"cohort": str(obs + 1), "obs_year": obs, "sector": c["sector"], "default_12m": default})
            row.update({f"m_{i + 1}": v for i, v in enumerate(series)})
            rows.append(row)
    return pd.DataFrame(rows)


def main(argv=None) -> dict:
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", help="CSV export of granted loans with outcomes")
    source.add_argument("--synthetic", action="store_true", help="demonstration on the synthetic panel")
    args = parser.parse_args(argv)
    df = synthetic_dataset() if args.synthetic else pd.read_csv(args.input)
    result = run(df)
    if args.synthetic:
        result["report"]["disclaimer"] = "SYNTHETIC DATA ONLY — démonstration du pipeline, pas une validation."
        result["candidate"]["disclaimer"] = result["report"]["disclaimer"]
    OUT_REPORT.write_text(json.dumps(result["report"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    OUT_CANDIDATE.write_text(json.dumps(result["candidate"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    out = main()
    r = out["report"]
    print(json.dumps({k: r[k] for k in ("quality", "expert_grid_test", "pd_by_band_train", "psi_train_test",
                                         "profile_group_gap", "decision", "failed_gates")}, indent=1, ensure_ascii=False))
