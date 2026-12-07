"""Seasonal backtest on SYNTHETIC data (CONCEPTION.md E10). Not evidence about real borrowers.

Question measured: among loans that the ANNUAL model calls affordable (fixed annuity ≤ 50 % of
the average monthly cash flow, total debt ≤ 40 %), how many hit at least one month where the
fixed installment exceeds the real seasonal cash flow? (Law 1: default happens in a month.)
And does the seasonal schedule of the v3 engine remove those uncovered months?

Run from backend/:  python ml/scoring/training/seasonal_backtest.py
Output: ml/scoring/evaluation/seasonal_report.json
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.modules.scoring import affordability, seasonal_calendar as sc  # noqa: E402
from app.modules.scoring import seasonal_capacity as cap  # noqa: E402
from app.modules.scoring.profiles import detect_profile  # noqa: E402
from synthetic_data import generate  # noqa: E402
from train_evaluate import _summary  # noqa: E402

OUT = BACKEND / "ml" / "scoring" / "evaluation" / "seasonal_report.json"
OCCUPATIONS = {
    "artisanat_tourisme": "artisanat",
    "oleiculture": "olives",
    "sante": "infirmière",
    "commerce_habillement": "habillement",
    "elevage_ovin": "élevage",
    "salarie": "salarié",
}
START = date(2026, 4, 15)
TERM, RATE = 12, 0.257


def main(n: int = 3000) -> dict:
    df = generate(n=n).dropna(subset=["existing_monthly_debt_millimes"])
    report = {"disclaimer": "SYNTHETIC DATA ONLY.", "loan": "1,5 mois de revenu sur 12 mois à 25,7 %",
              "start": START.isoformat(), "by_profile": {}}
    for key, sector in OCCUPATIONS.items():
        annual_ok = trapped = seasonal_fixed = schedule_feasible_on_trapped = 0
        for row in df.itertuples(index=False):
            fs = _summary(row)
            amount = int(fs.monthly_income_millimes * 1.5) // 1000 * 1000
            if amount <= 0:
                continue
            annual = affordability.assess(fs.user_id, fs, amount, TERM, RATE)
            if annual.level != "COMFORTABLE":
                continue
            annual_ok += 1
            profile = detect_profile(fs, sector)
            months = cap.project(fs, profile, 2026, 5, TERM)
            fixed = annual.monthly_installment_millimes
            if any(m.cash < fixed for m in months):
                trapped += 1
                a = cap.assess(fs, profile, amount, TERM, RATE, START)
                if a.schedule.feasible:
                    schedule_feasible_on_trapped += 1
        report["by_profile"][key] = {
            "calendar": sc.label(key),
            "annual_model_comfortable": annual_ok,
            "fixed_installment_uncovered_some_month": trapped,
            "share_trapped": round(trapped / annual_ok, 4) if annual_ok else None,
            "seasonal_schedule_covers_trapped": schedule_feasible_on_trapped,
            "share_rescued_by_seasonal_schedule": round(schedule_feasible_on_trapped / trapped, 4) if trapped else None,
        }
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    print(json.dumps(main(), indent=1, ensure_ascii=False))
