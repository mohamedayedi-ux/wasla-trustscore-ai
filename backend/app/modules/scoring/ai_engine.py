"""Deterministic, explainable EXPERT scorecard (grid v2), not a trained or validated model.

Method (ml/scoring/METHODOLOGIE.md): judgmental points grid by tranches, the standard
cold-start approach when no repayment history exists (CGAP/Schreiner); same structure as
a statistical scorecard (Siddiqi) so it can later be recalibrated on real defaults.
- Every input is optional: a missing value stays ``None`` and is never read as zero.
- The financial score only uses financial behaviour. Sponsorship / trust evidence
  never raises the score: it only feeds ``data_confidence`` (how well the data is
  documented), because a sponsorship does not guarantee solvency.
- No default probability is produced: it stays ``None`` until a model is validated.
"""

from dataclasses import dataclass, field

from app.shared.contracts import FinancialSummary, ScoreFactor, TrustSummary

MODEL_VERSION = "grid-v2.0-expert-unvalidated"

# Minimum number of available behaviour signals (out of len(WEIGHTS)) to emit a score.
MIN_SIGNALS = 4

# Relative weights of each behaviour signal (sum = 100). Chosen by hand for the demo.
# v1.3: evidence quality (verified share, sponsorships) no longer enters the score; it
# only feeds data_confidence. Synthetic validation (ml/scoring/evaluation/REPORT.md)
# showed the evidence-on-score rules cut AUC and penalised women/rural profiles.
WEIGHTS: dict[str, float] = {
    "cashflow_margin": 24,
    "debt_burden": 18,
    "savings_buffer": 12,
    "income_stability": 20,
    "payment_regularity": 20,
    "history_depth": 6,
}

# Points grid by tranches (monotone; max points of each characteristic = its weight).
# "ge": first tranche whose lower bound <= value; "le": first tranche whose upper bound >= value.
# Values below/above every tranche get 0 points. See SCORING_CRITERIA.md §3.
GRID: dict[str, tuple[str, list[tuple[float, int, str]]]] = {
    "cashflow_margin": ("ge", [
        (0.50, 24, "≥ 50 %"), (0.40, 22, "40–50 %"), (0.30, 19, "30–40 %"),
        (0.20, 15, "20–30 %"), (0.10, 10, "10–20 %"), (0.0, 5, "0–10 %"),
    ]),
    "debt_burden": ("le", [
        (0.0, 18, "aucune dette"), (0.10, 15, "≤ 10 %"), (0.20, 11, "10–20 %"),
        (0.30, 7, "20–30 %"), (0.40, 3, "30–40 %"),
    ]),
    "savings_buffer": ("ge", [
        (3.0, 12, "≥ 3 mois"), (2.0, 10, "2–3 mois"), (1.0, 7, "1–2 mois"),
        (0.5, 4, "0,5–1 mois"), (1e-9, 2, "< 0,5 mois"),
    ]),
    "income_stability": ("ge", [
        (0.9, 20, "≥ 90 %"), (0.8, 16, "80–90 %"), (0.7, 12, "70–80 %"),
        (0.6, 8, "60–70 %"), (0.5, 4, "50–60 %"),
    ]),
    "payment_regularity": ("ge", [
        (0.9, 20, "≥ 90 %"), (0.8, 16, "80–90 %"), (0.7, 12, "70–80 %"),
        (0.6, 8, "60–70 %"), (0.5, 4, "50–60 %"),
    ]),
}
HISTORY_MONTHS_GRID = [(12, 3, "≥ 12 mois"), (6, 2, "6–11 mois"), (3, 1, "3–5 mois")]
HISTORY_TX_GRID = [(48, 3, "≥ 48 opérations"), (24, 2, "24–47 opérations"), (12, 1, "12–23 opérations")]
# Used by data_confidence (history component) and alerts.
HISTORY_TARGET_MONTHS = 12
HISTORY_TARGET_TRANSACTIONS = 48

# Optional haircut on declared (unverified) income in the capacity criteria.
# v1.2 used 0.8; v1.3 = 1.0 (no haircut, decided after the synthetic fairness audit). Kept configurable
# so the offline ablation can still measure the 0.8 variant.
DECLARED_INCOME_WEIGHT = 1.0
# Consistency checks raising review alerts W8-W10 (they never change the score).
MIN_TRANSACTIONS_PER_MONTH = 2
MAX_SAVINGS_MONTHS_OF_INCOME = 24
MIN_EXPENSE_SHARE = 0.10

# Interpretation bands (display only, never a decision). See SCORING_CRITERIA.md §6.
BANDS: list[tuple[float, str, str]] = [
    (80, "A", "Profil solide et documenté"),
    (60, "B", "Profil favorable, points à surveiller"),
    (40, "C", "Profil fragile, accompagnement conseillé"),
    (0, "D", "Profil sous tension, priorité à la consolidation"),
]
CONFIDENCE_LEVELS: list[tuple[float, str]] = [(0.7, "élevée"), (0.4, "moyenne"), (0, "faible")]

# Review alert thresholds. See SCORING_CRITERIA.md §7.
ALERT_DEBT_RATIO = 0.4
ALERT_MIN_MONTHS = 3
ALERT_MIN_TRANSACTIONS = 12
ALERT_LOW_CONFIDENCE = 0.4
ALERT_MOSTLY_DECLARED = 0.2

LABELS: dict[str, str] = {
    "cashflow_margin": "Marge de trésorerie mensuelle",
    "debt_burden": "Poids des dettes existantes",
    "savings_buffer": "Épargne de précaution",
    "income_stability": "Stabilité des revenus",
    "payment_regularity": "Régularité des paiements",
    "history_depth": "Profondeur de l'historique",
}


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _tranche(value: float, mode: str, table: list[tuple[float, int, str]]) -> tuple[int, str]:
    """(points, tranche label) of a value in a monotone grid; 0 points outside the grid."""
    for bound, points, label in table:
        if (mode == "ge" and value >= bound) or (mode == "le" and value <= bound):
            return points, label
    return 0, "hors repères"


def grid_points(key: str, value: float | None, features: "ScoringFeatures | None" = None):
    """Points and tranche for one characteristic, or (None, None) if unavailable."""
    if key == "history_depth":
        if features is None or features.transaction_count == 0:
            return None, None
        m_pts, m_lbl = _tranche(features.period_months, "ge", HISTORY_MONTHS_GRID)
        t_pts, t_lbl = _tranche(features.transaction_count, "ge", HISTORY_TX_GRID)
        return m_pts + t_pts, f"{m_lbl} ; {t_lbl}"
    if value is None:
        return None, None
    mode, table = GRID[key]
    return _tranche(value, mode, table)


@dataclass(frozen=True)
class ScoringFeatures:
    """Raw signals extracted from the contracts. ``None`` = unavailable."""

    period_months: int
    transaction_count: int
    monthly_income_millimes: int | None
    monthly_business_expenses_millimes: int | None
    monthly_personal_expenses_millimes: int | None
    existing_monthly_debt_millimes: int | None
    savings_millimes: int | None
    income_stability: float | None
    payment_regularity: float | None
    verified_transactions_ratio: float | None
    sector: str | None
    available_monthly_cashflow_millimes: int | None
    cashflow_margin: float | None
    debt_service_ratio: float | None
    savings_months: float | None
    prudent_income_millimes: int | None = None
    prudent_cashflow_margin: float | None = None
    prudent_debt_service_ratio: float | None = None
    stability_seasonal: bool = False  # True when measured against the profile's seasonal rhythm
    sub_scores: dict[str, float | None] = field(default_factory=dict)
    points: dict[str, int | None] = field(default_factory=dict)
    tranches: dict[str, str | None] = field(default_factory=dict)


MIN_SERIES_MONTHS = 6


def seasonal_stability(
    monthly_incomes: list[int],
    calendar_key: str,
    start_year: int,
    start_month: int,
) -> float | None:
    """Income stability measured against the profile's own seasonal rhythm (CONCEPTION §5).

    expected_m = mean × coefficient(profile, m)  ;  stability = max(0, 1 − std(real/expected − 1)).
    An artisan strong in summer and weak in winter is stable if she follows her season.
    Returns None with fewer than MIN_SERIES_MONTHS months or a non-positive mean.
    """
    from . import seasonal_calendar as sc
    from .seasonal_capacity import add_months

    n = len(monthly_incomes)
    if n < MIN_SERIES_MONTHS:
        return None
    mean = sum(monthly_incomes) / n
    if mean <= 0:
        return None
    coefs = []
    for i in range(n):
        y, m = add_months(start_year, start_month, i)
        coefs.append(sc.coefficients_for_month(calendar_key, y, m)[0])
    # Re-centre the expected profile on the observed window (window may not be a full year).
    scale = sum(coefs) / n
    deviations = [inc / (mean * c / scale) - 1 for inc, c in zip(monthly_incomes, coefs) if c > 0]
    var = sum(d * d for d in deviations) / len(deviations) - (sum(deviations) / len(deviations)) ** 2
    return round(_clamp(1 - max(0.0, var) ** 0.5), 4)


def extract_features(
    financial_summary: FinancialSummary,
    business_profile=None,
    seasonal_income_stability: float | None = None,
    payment_regularity: float | None = None,
) -> ScoringFeatures:
    """Derive ratios from FinancialSummary; never substitute zero for a missing value.

    `seasonal_income_stability` (from `seasonal_stability`) replaces the raw stability when a
    monthly series is available: seasonality is the profile's rhythm, not instability.
    """
    fs = financial_summary
    seasonal_used = seasonal_income_stability is not None
    if seasonal_used:
        fs = fs.model_copy(update={"income_stability": seasonal_income_stability})
    if payment_regularity is not None:
        # Behavioural regularity blended with real repayments (behaviour.blended_regularity).
        fs = fs.model_copy(update={"payment_regularity": payment_regularity})
    income = fs.monthly_income_millimes
    business = fs.monthly_business_expenses_millimes
    personal = fs.monthly_personal_expenses_millimes
    debt = fs.existing_monthly_debt_millimes
    savings = fs.savings_millimes

    outflows = (
        None
        if business is None or personal is None or debt is None
        else business + personal + debt
    )
    cashflow = None if income is None or outflows is None else income - outflows
    cashflow_margin = (
        None if cashflow is None or not income else cashflow / income
    )
    debt_service_ratio = None if debt is None or not income else debt / income
    living_costs = None if business is None or personal is None else business + personal
    savings_months = (
        None if savings is None or not living_costs else savings / living_costs
    )

    # Prudent income: verified part at 100 %, declared part at DECLARED_INCOME_WEIGHT.
    verified = fs.verified_transactions_ratio
    prudent_income = (
        None
        if income is None
        else income
        if verified is None
        else round(income * (verified + (1 - verified) * DECLARED_INCOME_WEIGHT))
    )
    prudent_margin = (
        None
        if outflows is None or not prudent_income
        else (prudent_income - outflows) / prudent_income
    )
    prudent_debt_ratio = None if debt is None or not prudent_income else debt / prudent_income

    raw = {
        "cashflow_margin": prudent_margin,
        "debt_burden": prudent_debt_ratio,
        "savings_buffer": savings_months,
        "income_stability": fs.income_stability,
        "payment_regularity": fs.payment_regularity,
    }

    features = ScoringFeatures(
        period_months=fs.period_months,
        transaction_count=fs.transaction_count,
        monthly_income_millimes=income,
        monthly_business_expenses_millimes=business,
        monthly_personal_expenses_millimes=personal,
        existing_monthly_debt_millimes=debt,
        savings_millimes=savings,
        income_stability=fs.income_stability,
        payment_regularity=fs.payment_regularity,
        verified_transactions_ratio=fs.verified_transactions_ratio,
        sector=getattr(business_profile, "sector", None) or None,
        available_monthly_cashflow_millimes=cashflow,
        cashflow_margin=cashflow_margin,
        debt_service_ratio=debt_service_ratio,
        savings_months=savings_months,
        prudent_income_millimes=prudent_income,
        prudent_cashflow_margin=prudent_margin,
        prudent_debt_service_ratio=prudent_debt_ratio,
        stability_seasonal=seasonal_used,
    )
    # Sub-score = grid points / max points of the characteristic (0-1).
    for key in WEIGHTS:
        points, tranche = grid_points(key, raw.get(key), features)
        features.sub_scores[key] = None if points is None else points / WEIGHTS[key]
        features.points[key] = points
        features.tranches[key] = tranche
    return features


def predict_credit_score(features: ScoringFeatures) -> float | None:
    """Weighted average of available sub-scores, 0-100. None if data is insufficient.

    Missing signals are excluded and the remaining weights renormalised; the loss of
    information is reflected in ``data_confidence``, not by treating them as zero.
    """
    if features.monthly_income_millimes is None:
        return None
    available = {k: v for k, v in features.sub_scores.items() if v is not None}
    if len(available) < MIN_SIGNALS:
        return None
    total_weight = sum(WEIGHTS[k] for k in available)
    score = 100 * sum(WEIGHTS[k] * v for k, v in available.items()) / total_weight
    return round(_clamp(score, 0, 100), 1)


def calculate_data_confidence(
    financial_summary: FinancialSummary,
    trust_summary: TrustSummary | None,
    business_profile=None,
) -> float:
    """How well the profile is documented (0-1). Not a probability of repayment.

    40 % field coverage, 20 % verified transactions, 20 % history depth,
    20 % documentary evidence confidence (TrustCircle). Missing parts add 0.
    """
    fs = financial_summary
    fields = [
        fs.monthly_income_millimes,
        fs.monthly_business_expenses_millimes,
        fs.monthly_personal_expenses_millimes,
        fs.existing_monthly_debt_millimes,
        fs.savings_millimes,
        fs.income_stability,
        fs.payment_regularity,
        fs.verified_transactions_ratio,
        getattr(business_profile, "sector", None) or None,
    ]
    coverage = sum(value is not None for value in fields) / len(fields)
    verified = fs.verified_transactions_ratio or 0.0
    history = (
        0.0
        if fs.transaction_count == 0
        else 0.5 * _clamp(fs.period_months / HISTORY_TARGET_MONTHS)
        + 0.5 * _clamp(fs.transaction_count / (HISTORY_TARGET_TRANSACTIONS / 2))
    )
    evidence = (
        trust_summary.evidence_confidence
        if trust_summary is not None and trust_summary.evidence_confidence is not None
        else 0.0
    )
    confidence = 0.4 * coverage + 0.2 * verified + 0.2 * history + 0.2 * evidence
    return round(_clamp(confidence), 2)


def _describe(key: str, f: ScoringFeatures) -> str:
    def dt(millimes: int | None) -> str:
        return "indisponible" if millimes is None else f"{millimes / 1000:,.0f} DT".replace(",", " ")

    haircut = (
        f.prudent_income_millimes is not None
        and f.monthly_income_millimes is not None
        and f.prudent_income_millimes < f.monthly_income_millimes
    )
    prudence = (
        f" Évalué sur un revenu prudent de {dt(f.prudent_income_millimes)} "
        f"(part déclarée comptée à {DECLARED_INCOME_WEIGHT:.0%})."
        if haircut
        else ""
    )
    if key == "cashflow_margin":
        return (
            f"Après charges et dettes déclarées, il reste {dt(f.available_monthly_cashflow_millimes)} "
            f"par mois, soit {f.cashflow_margin:.0%} des revenus." + prudence
        )
    if key == "debt_burden":
        return (
            f"Les dettes existantes représentent {f.debt_service_ratio:.0%} des revenus mensuels."
            + prudence
        )
    if key == "savings_buffer":
        return f"L'épargne couvre environ {f.savings_months:.1f} mois de dépenses."
    if key == "income_stability":
        if f.stability_seasonal:
            return (
                f"Stabilité mesurée par rapport au rythme saisonnier de votre métier : "
                f"{f.income_stability:.0%} (une saison haute et une saison basse normales ne pénalisent pas)."
            )
        return f"Indice de stabilité des revenus : {f.income_stability:.0%}."
    if key == "payment_regularity":
        return f"Indice de régularité des paiements : {f.payment_regularity:.0%}."
    return f"{f.transaction_count} opérations sur {f.period_months} mois."


def _grid_text(key: str, f: ScoringFeatures) -> str:
    return f" Grille : {f.points[key]}/{WEIGHTS[key]:g} pts (tranche {f.tranches[key]})."


def reason_codes(features: ScoringFeatures, top: int = 2) -> list[tuple[str, int]]:
    """Largest point shortfalls vs. the maximum (actionable improvement axes)."""
    gaps = [
        (LABELS[k], int(WEIGHTS[k] - p))
        for k, p in features.points.items()
        if p is not None and WEIGHTS[k] - p > 0
    ]
    return sorted(gaps, key=lambda g: -g[1])[:top]


def explain_prediction(features: ScoringFeatures) -> list[ScoreFactor]:
    """One factor per signal. Contribution = points vs. a neutral 50/100 baseline."""
    available = {k: v for k, v in features.sub_scores.items() if v is not None}
    total_weight = sum(WEIGHTS[k] for k in available) or 1
    factors: list[ScoreFactor] = []
    for key, value in features.sub_scores.items():
        if value is None:
            factors.append(
                ScoreFactor(
                    name=LABELS[key],
                    impact="neutral",
                    contribution=None,
                    explanation="Donnée indisponible : non prise en compte, sans pénalité.",
                )
            )
            continue
        impact = "positive" if value >= 0.6 else "negative" if value < 0.4 else "neutral"
        factors.append(
            ScoreFactor(
                name=LABELS[key],
                impact=impact,
                contribution=round(100 * WEIGHTS[key] / total_weight * (value - 0.5), 1),
                explanation=_describe(key, features) + _grid_text(key, features),
            )
        )
    factors.sort(
        key=lambda f: -abs(f.contribution) if f.contribution is not None else 1
    )
    return factors


def score_band(score: float | None) -> tuple[str, str] | None:
    """(code, label) of the interpretation band, or None without a score."""
    if score is None:
        return None
    return next((code, label) for floor, code, label in BANDS if score >= floor)


def default_probability(score: float | None) -> float | None:
    """PD by band, ONLY when a validated calibration is configured (else None, as required)."""
    from . import seasonal_calendar as sc

    params = sc.params()
    table, validated = params.get("pd_by_band"), params.get("pd_validated", False)
    band = score_band(score)
    if not validated or not table or band is None:
        return None
    return table.get(band[0])


def confidence_level(confidence: float) -> str:
    return next(label for floor, label in CONFIDENCE_LEVELS if confidence >= floor)


ORIENTATIONS = {
    "R1": "Revue standard",
    "R2": "Revue approfondie",
    "R3": "Compléter le dossier ou consolider avant financement",
}
# Alerts that lift R1 to at least R2 (capacity or documentary concern).
ESCALATING_ALERTS = (
    "W1_HIGH_DEBT",
    "W2_NEGATIVE_CASHFLOW",
    "W5_TRUST_ANOMALY",
    "W11_RAMADAN_ORIGINATION",
    "W13_SECTOR_STRESS_FAIL",
    "W15_EVENT_OVERINDEBTEDNESS",
    "W17_REPAYMENT_INCIDENT",
)


def review_orientation(
    score: float | None,
    confidence: float,
    alert_codes: list[str],
    no_admissible_income: bool = False,
    recent_default: bool = False,
) -> str:
    """Review orientation matrix (METHODOLOGIE.md §7). Guides the human, never decides.

    A profile without admissible income (sans emploi) is always R3 for credit (P8).
    """
    if no_admissible_income or recent_default:
        return "R3"
    level = confidence_level(confidence)
    band = score_band(score)
    if band is None or level == "faible" or band[0] == "D":
        return "R3"
    if band[0] in ("A", "B") and level == "élevée":
        orientation = "R1"
    else:
        orientation = "R2"
    if orientation == "R1" and any(code in ESCALATING_ALERTS for code in alert_codes):
        orientation = "R2"
    return orientation


def _alert(code: str, title: str, text: str) -> ScoreFactor:
    return ScoreFactor(
        name=f"{code} · {title}", impact="neutral", contribution=None, explanation=text
    )


def build_alerts(
    features: ScoringFeatures,
    data_confidence: float,
    trust_summary: TrustSummary | None,
    is_mock: bool,
) -> list[ScoreFactor]:
    """Review alerts W1-W10. Informational only: they never change the score."""
    f = features
    alerts: list[ScoreFactor] = []
    if f.debt_service_ratio is not None and f.debt_service_ratio > ALERT_DEBT_RATIO:
        alerts.append(
            _alert(
                "W1_HIGH_DEBT",
                "Endettement élevé",
                f"Les dettes représentent {f.debt_service_ratio:.0%} des revenus, au-delà du "
                f"repère prudentiel de {ALERT_DEBT_RATIO:.0%}.",
            )
        )
    if f.available_monthly_cashflow_millimes is not None and f.available_monthly_cashflow_millimes <= 0:
        alerts.append(
            _alert(
                "W2_NEGATIVE_CASHFLOW",
                "Trésorerie nulle ou négative",
                "Aucune capacité mensuelle disponible selon les données déclarées.",
            )
        )
    if f.period_months < ALERT_MIN_MONTHS or f.transaction_count < ALERT_MIN_TRANSACTIONS:
        alerts.append(
            _alert(
                "W3_SHORT_HISTORY",
                "Historique court",
                f"{f.transaction_count} opération(s) sur {f.period_months} mois : trop peu pour "
                "dégager une tendance fiable.",
            )
        )
    if data_confidence < ALERT_LOW_CONFIDENCE:
        alerts.append(
            _alert(
                "W4_LOW_CONFIDENCE",
                "Fiabilité faible",
                f"Fiabilité des données {data_confidence:.0%} : score à interpréter avec prudence.",
            )
        )
    if trust_summary is not None and trust_summary.anomaly_flags:
        alerts.append(
            _alert(
                "W5_TRUST_ANOMALY",
                "Point documentaire à vérifier",
                f"{len(trust_summary.anomaly_flags)} incohérence(s) signalée(s) par TrustCircle : "
                "revue humaine recommandée. Aucun effet sur le score, ce n'est pas une accusation.",
            )
        )
    if (
        f.verified_transactions_ratio is not None
        and f.verified_transactions_ratio < ALERT_MOSTLY_DECLARED
    ):
        alerts.append(
            _alert(
                "W6_MOSTLY_DECLARED",
                "Données surtout déclaratives",
                f"Seulement {f.verified_transactions_ratio:.0%} des opérations sont vérifiées.",
            )
        )
    if (
        f.monthly_income_millimes
        and f.transaction_count < MIN_TRANSACTIONS_PER_MONTH * f.period_months
    ):
        alerts.append(
            _alert(
                "W8_LOW_ACTIVITY_FOR_INCOME",
                "Activité faible au regard des revenus",
                f"{f.transaction_count} opération(s) sur {f.period_months} mois pour les revenus "
                "déclarés : vérifier que toutes les ventes sont enregistrées.",
            )
        )
    if (
        f.savings_millimes is not None
        and f.monthly_income_millimes
        and f.savings_millimes > MAX_SAVINGS_MONTHS_OF_INCOME * f.monthly_income_millimes
    ):
        alerts.append(
            _alert(
                "W9_UNUSUAL_SAVINGS",
                "Épargne inhabituelle",
                f"L'épargne dépasse {MAX_SAVINGS_MONTHS_OF_INCOME} mois de revenus : "
                "justificatif recommandé.",
            )
        )
    if (
        f.monthly_income_millimes
        and f.monthly_business_expenses_millimes is not None
        and f.monthly_personal_expenses_millimes is not None
        and f.monthly_business_expenses_millimes + f.monthly_personal_expenses_millimes
        < MIN_EXPENSE_SHARE * f.monthly_income_millimes
    ):
        alerts.append(
            _alert(
                "W10_EXPENSES_UNDERSTATED",
                "Dépenses possiblement sous-déclarées",
                f"Les dépenses représentent moins de {MIN_EXPENSE_SHARE:.0%} des revenus : "
                "vérifier l'exhaustivité du journal.",
            )
        )
    if is_mock:
        alerts.append(
            _alert(
                "W7_MOCK_INPUT",
                "Données de démonstration",
                "Résultat calculé sur des données fictives de démonstration.",
            )
        )
    return alerts


ALERT_CATALOGUE: list[tuple[str, str, str]] = [
    ("W1_HIGH_DEBT", "Endettement élevé", "dettes / revenu > 40 %"),
    ("W2_NEGATIVE_CASHFLOW", "Trésorerie nulle ou négative", "revenu − charges − dettes ≤ 0"),
    ("W3_SHORT_HISTORY", "Historique court", "moins de 3 mois ou moins de 12 opérations"),
    ("W4_LOW_CONFIDENCE", "Fiabilité faible", "fiabilité des données < 0,40"),
    ("W5_TRUST_ANOMALY", "Point documentaire à vérifier", "anomalie signalée par TrustCircle"),
    ("W6_MOSTLY_DECLARED", "Données surtout déclaratives", "opérations vérifiées < 20 %"),
    ("W7_MOCK_INPUT", "Données de démonstration", "une entrée a is_mock = true"),
    ("W8_LOW_ACTIVITY_FOR_INCOME", "Activité faible au regard des revenus", "< 2 opérations par mois avec revenus"),
    ("W9_UNUSUAL_SAVINGS", "Épargne inhabituelle", "épargne > 24 mois de revenu"),
    ("W10_EXPENSES_UNDERSTATED", "Dépenses possiblement sous-déclarées", "dépenses < 10 % du revenu"),
    ("W11_RAMADAN_ORIGINATION", "Demande pendant le Ramadan", "date de la demande dans le Ramadan"),
    ("W12_OUTSIDE_WINDOW", "Hors fenêtre favorable", "financement hors période favorable du profil"),
    ("W13_SECTOR_STRESS_FAIL", "Saison ratée non supportée", "stress haute saison −40 % échoué"),
    ("W14_LADDER_EXCEEDED", "Montant au-delà du palier", "montant demandé > palier actuel"),
    ("W15_EVENT_OVERINDEBTEDNESS", "Période de dépenses élevées", "profil fragilisé, fenêtre de protection active"),
    ("W16_PROFILE_MISMATCH", "Profil à confirmer", "profil déclaré incohérent avec les flux"),
    ("W17_REPAYMENT_INCIDENT", "Incident de remboursement", "défaut (→ R3) ou retards > 7 j sur 12 mois (→ R2)"),
]


def context_alerts(
    profile_mismatch: list[str],
    in_ramadan: bool,
    protection_events: list[str],
    sector_stress_failed: bool = False,
    requested_millimes: int | None = None,
    ladder_cap_millimes: int | None = None,
    outside_window: bool = False,
    recent_default: bool = False,
    recent_late: int = 0,
) -> list[ScoreFactor]:
    """Context alerts W11-W16 (CONCEPTION.md §11). Informational: never change the score."""
    alerts: list[ScoreFactor] = []
    if in_ramadan:
        alerts.append(_alert(
            "W11_RAMADAN_ORIGINATION", "Demande pendant le Ramadan",
            "Les prêts accordés pendant le Ramadan font davantage défaut (+10 à 15 %, Turquie) : revue renforcée.",
        ))
    if outside_window:
        alerts.append(_alert(
            "W12_OUTSIDE_WINDOW", "Hors fenêtre favorable",
            "Financement demandé en dehors de la période favorable du profil : vérifier l'usage productif.",
        ))
    if sector_stress_failed:
        alerts.append(_alert(
            "W13_SECTOR_STRESS_FAIL", "Saison ratée non supportée",
            "Si la haute saison échoue (−40 %), les échéances ne seraient plus couvertes.",
        ))
    if requested_millimes is not None and ladder_cap_millimes is not None and requested_millimes > ladder_cap_millimes:
        alerts.append(_alert(
            "W14_LADDER_EXCEEDED", "Montant au-delà du palier",
            f"Montant demandé supérieur au palier actuel ({ladder_cap_millimes / 1000:,.0f} DT).".replace(",", " "),
        ))
    if protection_events:
        alerts.append(_alert(
            "W15_EVENT_OVERINDEBTEDNESS", "Période de dépenses élevées",
            f"Profil fragilisé par {', '.join(protection_events)} : pas de crédit de consommation, épargne ou produit adapté.",
        ))
    if profile_mismatch:
        alerts.append(_alert(
            "W16_PROFILE_MISMATCH", "Profil à confirmer", " ".join(profile_mismatch),
        ))
    if recent_default:
        alerts.append(_alert(
            "W17_REPAYMENT_INCIDENT", "Défaut récent",
            "Un retard de 30 jours ou plus dans les 12 derniers mois : consolidation conseillée (R3).",
        ))
    elif recent_late:
        alerts.append(_alert(
            "W17_REPAYMENT_INCIDENT", "Retards récents",
            f"{recent_late} échéance(s) en retard de plus de la tolérance dans les 12 derniers mois.",
        ))
    return alerts


def get_latest_score(user_id):
    """Latest persisted ScoreResult, or None."""
    from app.core.database import SessionLocal
    from . import repository

    with SessionLocal() as db:
        return repository.get_latest(db, user_id)
