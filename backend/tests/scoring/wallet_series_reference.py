"""REFERENCE producer for the monthly income series (tests and member-3 handoff only).

Not wired to the gateway: it documents, executably, the aggregation rules expected from
Sawti Pay's ``get_monthly_income_series`` (HANDOFF_V2.md §6):

- economic income only: INCOME rows; TRANSFER_IN / TRANSFER_OUT are never income;
- each transaction_id counted once (no double counting);
- rejected / cancelled rows excluded;
- calendar month in UTC; the current UTC month is IN_PROGRESS;
- a month without any recorded operation is NOT_OBSERVED (income null), never zero;
- a month with operations but no income is COMPLETE with income 0 (observed zero).
"""

from __future__ import annotations

from datetime import date, datetime, timezone

EXCLUDED_STATUS = {"REJECTED", "CANCELLED", "FAILED"}


def _utc_month(value: str) -> tuple[int, int]:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    moment = moment.astimezone(timezone.utc)
    return moment.year, moment.month


def monthly_series_from_transactions(transactions: list[dict], user_id: str, today: date, is_mock: bool = True) -> dict:
    seen: set[str] = set()
    income: dict[tuple[int, int], int] = {}
    activity: dict[tuple[int, int], int] = {}
    for tx in transactions:
        if str(tx["user_id"]) != str(user_id) or tx["transaction_id"] in seen:
            continue
        seen.add(tx["transaction_id"])
        if tx.get("status") in EXCLUDED_STATUS or tx.get("verification_status") == "REJECTED":
            continue
        key = _utc_month(tx["created_at"])
        if key > (today.year, today.month):
            continue
        activity[key] = activity.get(key, 0) + 1
        if tx["transaction_type"] == "INCOME":
            income[key] = income.get(key, 0) + int(tx["amount_millimes"])
    if not activity:
        return {"user_id": str(user_id), "source": "reference", "is_mock": is_mock, "months": []}
    y, m = min(activity)
    months = []
    while (y, m) <= (today.year, today.month):
        key = (y, m)
        if key == (today.year, today.month):
            status, value = "IN_PROGRESS", income.get(key, 0)
        elif key in activity:
            status, value = "COMPLETE", income.get(key, 0)
        else:
            status, value = "NOT_OBSERVED", None
        months.append({"month": f"{y}-{m:02d}", "status": status, "income_millimes": value,
                       "transaction_count": activity.get(key, 0)})
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return {"user_id": str(user_id), "source": "reference", "is_mock": is_mock, "months": months}
