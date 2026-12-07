"""Synthetic population of informal micro-entrepreneurs — SYNTHETIC, NOT REAL DATA.

Purpose: exercise the scoring pipeline (validation metrics, SHAP, fairness audit)
before any real repayment history exists. Every number produced from this data is a
property of these assumptions, never evidence about real borrowers.

Data-generating process (seeded, reproducible):
- True monthly income ~ lognormal (median 1 500 DT); sector shifts level and volatility.
- Expenses / debt / savings as shares of true income; savings in months of expenses.
- Income stability = 1 - coefficient of variation of monthly income.
- Payment regularity degrades with financial stress.
- Verified share of operations is LOWER for women and rural profiles (inclusion gap:
  ~29 % of Tunisian women banked). This is the bias the fairness audit must detect.
- Misreporting: ~12 % "inflators" declare income x1.1-1.5 and expenses x0.6-0.9, more
  likely when little is verified. Verified share of their income is reported truthfully.
- Default (12-month, binary) depends ONLY on true financial behaviour + noise, never on
  gender or region. Any score gap between groups at equal risk is therefore unfair.
- ~8 % of optional fields are missing (null) to test the missing-data policy.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

SEED = 20261205
SECTORS = {  # name: (income multiplier, volatility multiplier, share)
    "artisanat": (1.0, 1.0, 0.35),
    "commerce": (1.2, 0.8, 0.30),
    "agriculture": (0.9, 1.6, 0.20),
    "services": (1.1, 0.9, 0.15),
}
TARGET_DEFAULT_RATE = 0.12


def _sigmoid(x):
    return 1 / (1 + np.exp(-x))


def generate(n: int = 20_000, seed: int = SEED) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    names = list(SECTORS)
    sector = rng.choice(names, size=n, p=[SECTORS[s][2] for s in names])
    inc_mult = np.array([SECTORS[s][0] for s in sector])
    vol_mult = np.array([SECTORS[s][1] for s in sector])
    gender = rng.choice(["F", "M"], size=n, p=[0.45, 0.55])
    region = rng.choice(["rural", "urbain"], size=n, p=[0.35, 0.65])

    true_income = rng.lognormal(np.log(1_500), 0.5, n) * inc_mult * 1000  # millimes
    business_share = rng.beta(4, 6, n)  # mean 0.40
    personal_share = rng.beta(3, 9, n)  # mean 0.25
    has_debt = rng.random(n) < 0.4
    debt_share = np.where(has_debt, rng.beta(2, 9, n), 0.0)  # mean ~0.18 when present
    cv = np.clip(rng.gamma(2, 0.08, n) * vol_mult, 0, 1)
    stability = 1 - cv
    months = rng.integers(1, 13, n)
    tx_per_month = rng.poisson(4, n) + 1
    tx_count = months * tx_per_month

    business = true_income * business_share
    personal = true_income * personal_share
    debt = true_income * debt_share
    true_margin = (true_income - business - personal - debt) / true_income
    savings_months = rng.exponential(1.0, n) * np.clip(true_margin + 0.5, 0.1, 1.5)
    savings = savings_months * (business + personal)

    stress = np.clip(0.3 - true_margin, 0, 1)
    regularity = np.clip(rng.beta(8, 2, n) - 0.6 * stress, 0, 1)

    verified_mean = 0.35 - 0.10 * (gender == "F") - 0.08 * (region == "rural")
    verified = np.clip(rng.beta(2, 2, n) * 2 * verified_mean, 0, 1)

    # Default: true behaviour only (no gender / region term).
    risk = (
        -4.0 * true_margin
        + 3.5 * debt_share
        - 2.0 * stability
        - 3.0 * (regularity - 0.8)
        - 0.5 * np.minimum(savings_months, 3)
        - 0.03 * months
        + 1.2 * ((true_margin < 0.1) & (stability < 0.6))
        + rng.normal(0, 0.7, n)
    )
    shift = np.quantile(risk, 1 - TARGET_DEFAULT_RATE)
    default = (rng.random(n) < _sigmoid(2.2 * (risk - shift) - 0.1)).astype(int)

    # Misreporting: declared part of income inflated, expenses deflated.
    inflator = rng.random(n) < 0.12 * (1.5 - verified)
    inflate = np.where(inflator, rng.uniform(1.1, 1.5, n), 1.0)
    deflate = np.where(inflator, rng.uniform(0.6, 0.9, n), 1.0)
    reported_income = true_income * (verified + (1 - verified) * inflate)

    df = pd.DataFrame(
        {
            "sector": sector,
            "gender": gender,  # audit only, never a feature
            "region": region,  # audit only, never a feature
            "period_months": months,
            "transaction_count": tx_count,
            "monthly_income_millimes": reported_income.round().astype("int64"),
            "monthly_business_expenses_millimes": (business * deflate).round().astype("int64"),
            "monthly_personal_expenses_millimes": (personal * deflate).round().astype("int64"),
            "existing_monthly_debt_millimes": debt.round().astype("int64"),
            "savings_millimes": savings.round().astype("int64"),
            "income_stability": stability.round(3),
            "payment_regularity": regularity.round(3),
            "verified_transactions_ratio": verified.round(3),
            "inflator": inflator.astype(int),  # audit only
            "default_12m": default,
        }
    )
    # Missing-data policy test: ~8 % nulls on optional fields.
    for col in [
        "existing_monthly_debt_millimes",
        "savings_millimes",
        "income_stability",
        "payment_regularity",
        "verified_transactions_ratio",
    ]:
        mask = rng.random(n) < 0.08
        df[col] = df[col].astype("object").where(~mask, None)
    return df


if __name__ == "__main__":
    data = generate()
    print(data.describe(include="all").T[["count", "mean"]].head(20))
    print("default rate:", data.default_12m.mean().round(3))
