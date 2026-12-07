"""Monthly income series: typed consumer of the Wallet contract (CONCEPTION §5).

The FinancialSummary contract only carries averages. The month-by-month series is read, in
this order:

1. ``module_gateway.get_monthly_income_series(user_id)`` once Sawti Pay (member 3) exposes it;
2. an optional ``monthly_income_series`` attribute of FinancialSummary if the contract evolves.

Expected payload (``MonthlyIncomeSeriesPayload``, documented in ml/scoring/HANDOFF_V2.md §6)::

    {"user_id": "<uuid>", "generated_at": "<UTC ISO 8601>", "is_mock": false,
     "source": "wallet",
     "months": [{"month": "2026-05", "status": "COMPLETE",
                 "income_millimes": 1840000, "transaction_count": 9}, ...]}

Rules applied here, whatever the producer does:

- only COMPLETE months are used; IN_PROGRESS months (and any month not yet finished in UTC)
  are excluded, never extrapolated;
- NOT_OBSERVED (or ``income_millimes = null``) is a gap, never a zero: it breaks the run;
- an observed month with ``income_millimes = 0`` is a real zero and is kept;
- a duplicated month is refused (double counting), a month in the future is refused;
- only the most recent run of consecutive complete months is used, so a 24-month history is
  never assumed (a short history keeps the raw stability fallback);
- provenance (``is_mock``) is propagated to the score.

Without a series the raw stability is kept. A real error from the producer propagates.
The Wallet producer must exclude transfers (TRANSFER_IN/OUT) and loan disbursements from
income; this module cannot see transactions and therefore trusts but documents that rule.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.shared.contracts import FinancialSummary

from . import ai_engine, seasonal_calendar as sc

MonthStatus = Literal["COMPLETE", "IN_PROGRESS", "NOT_OBSERVED"]


class MonthlyIncomePoint(BaseModel):
    """One calendar month (UTC) of economic income, in integer millimes."""

    model_config = ConfigDict(extra="ignore")
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    # null = not observed (never zero). 0 = observed month without income.
    income_millimes: int | None = Field(default=None, ge=0, strict=True)
    status: MonthStatus = "COMPLETE"
    transaction_count: int | None = Field(default=None, ge=0)


class MonthlyIncomeSeriesPayload(BaseModel):
    """Contract expected from Wallet (member 3). Backward compatible with the v1 payload
    ``{"months": [{"month", "income_millimes"}], "is_mock"}`` (status defaults to COMPLETE)."""

    model_config = ConfigDict(extra="ignore")
    user_id: UUID | None = None
    generated_at: datetime | None = None
    source: str = "wallet"
    is_mock: bool = False
    months: list[MonthlyIncomePoint] = Field(default_factory=list)


@dataclass(frozen=True)
class IncomeSeries:
    """Most recent run of consecutive COMPLETE months (the only part the engine uses)."""

    start_year: int
    start_month: int
    values: list[int]
    is_mock: bool
    excluded_in_progress: int = 0
    gaps: int = 0
    zero_months: int = 0
    source: str = "wallet"
    dropped_before_gap: int = 0

    @property
    def months(self) -> list[tuple[int, int]]:
        from .seasonal_capacity import add_months

        return [add_months(self.start_year, self.start_month, i) for i in range(len(self.values))]


@dataclass(frozen=True)
class SeriesDiagnostics:
    """What the series made possible, for the explanation and the handoff."""

    available: bool
    complete_months: int = 0
    used_months: int = 0
    excluded_in_progress: int = 0
    gaps: int = 0
    zero_months: int = 0
    is_mock: bool = False
    notes: list[str] = field(default_factory=list)


def _month_index(text: str) -> int:
    return int(text[:4]) * 12 + int(text[5:7]) - 1


def parse_payload(payload: dict | MonthlyIncomeSeriesPayload, user_id: UUID | None = None,
                  today: date | None = None) -> IncomeSeries | None:
    """Validate the Wallet payload and keep the most recent run of complete months."""
    data = payload if isinstance(payload, MonthlyIncomeSeriesPayload) else MonthlyIncomeSeriesPayload.model_validate(payload)
    if user_id is not None and data.user_id is not None and data.user_id != user_id:
        raise ValueError("Monthly income series belongs to another user")
    seen: set[str] = set()
    for point in data.months:
        if point.month in seen:
            raise ValueError(f"Duplicated month {point.month} in income series (double counting)")
        seen.add(point.month)
    current = None if today is None else today.year * 12 + today.month - 1
    if current is not None and any(_month_index(p.month) > current for p in data.months):
        raise ValueError("Income series contains a month in the future")

    complete: dict[int, int] = {}
    in_progress = 0
    for p in data.months:
        idx = _month_index(p.month)
        if p.status == "IN_PROGRESS" or (current is not None and idx == current):
            in_progress += 1  # an unfinished month is never extrapolated
        elif p.status == "NOT_OBSERVED" or p.income_millimes is None:
            continue  # unknown is not zero: the month stays a gap
        else:
            complete[idx] = p.income_millimes
    if not complete:
        return None
    ordered = sorted(complete)
    run = [ordered[-1]]
    for idx in reversed(ordered[:-1]):
        if run[0] - idx == 1:
            run.insert(0, idx)
        else:
            break
    return IncomeSeries(
        start_year=run[0] // 12,
        start_month=run[0] % 12 + 1,
        values=[complete[i] for i in run],
        is_mock=data.is_mock,
        excluded_in_progress=in_progress,
        gaps=(ordered[-1] - ordered[0] + 1) - len(ordered),
        zero_months=sum(1 for i in run if complete[i] == 0),
        source=data.source,
        dropped_before_gap=len(complete) - len(run),
    )


def _parse(months: list[dict], is_mock: bool) -> IncomeSeries | None:
    """v1 helper kept for existing callers/tests."""
    return parse_payload({"months": months, "is_mock": is_mock})


def load_income_series(user_id, financial: FinancialSummary, today: date | None = None) -> IncomeSeries | None:
    from app.integrations import module_gateway as gateway

    fetch = getattr(gateway, "get_monthly_income_series", None)
    if fetch is not None:
        payload = fetch(user_id)
        if payload is None:
            return None
        return parse_payload(payload, user_id=user_id, today=today)
    months = getattr(financial, "monthly_income_series", None)
    if months:
        return parse_payload({"months": months, "is_mock": financial.is_mock}, today=today)
    return None


def diagnostics(series: IncomeSeries | None) -> SeriesDiagnostics:
    if series is None:
        return SeriesDiagnostics(
            available=False,
            notes=["Série mensuelle des revenus non fournie par le wallet : stabilité calculée sur les moyennes."],
        )
    n = len(series.values)
    notes = []
    if n < ai_engine.MIN_SERIES_MONTHS:
        notes.append(f"{n} mois complets consécutifs : moins de {ai_engine.MIN_SERIES_MONTHS}, "
                     "correction saisonnière non appliquée.")
    if series.excluded_in_progress:
        notes.append("Mois en cours exclu : il n'est jamais extrapolé.")
    if series.gaps or series.dropped_before_gap:
        notes.append("Mois non observés : seule la dernière période continue est utilisée.")
    if series.zero_months:
        notes.append(f"{series.zero_months} mois observé(s) sans revenu (zéro réel, différent d'une absence).")
    return SeriesDiagnostics(
        available=True,
        complete_months=n + series.dropped_before_gap,
        used_months=n,
        excluded_in_progress=series.excluded_in_progress,
        gaps=series.gaps,
        zero_months=series.zero_months,
        is_mock=series.is_mock,
        notes=notes,
    )


def corrected_stability(financial: FinancialSummary, series: IncomeSeries | None, calendar_key: str) -> float | None:
    """Blend raw and seasonal stability with the configured weight (1.0 = seasonal only)."""
    if series is None:
        return None
    seasonal = ai_engine.seasonal_stability(series.values, calendar_key, series.start_year, series.start_month)
    if seasonal is None:
        return None
    weight = sc.params()["seasonal_stability_weight"]
    raw = financial.income_stability
    if raw is None:
        return seasonal
    return round(raw + weight * (seasonal - raw), 4)
