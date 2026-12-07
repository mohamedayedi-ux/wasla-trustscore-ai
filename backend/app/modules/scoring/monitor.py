"""Production monitoring from the stored scores (MODEL_CARD §10).

    python -m app.modules.scoring.monitor --reference 2026-11 --recent 2026-12

Uses the latest stored version per client in each month (current engine only), computes the
PSI of the score and the CSI of data confidence, and exits with 2 when revalidation is
required (so a scheduler can alert), 0 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys

from sqlalchemy import select

from app.core.database import SessionLocal

from . import ai_engine
from .models import FinancialScore
from .stability import report


def _period_values(period: str) -> tuple[list[float], list[float]]:
    year, month = (int(x) for x in period.split("-"))
    latest: dict = {}
    with SessionLocal() as db:
        rows = db.scalars(
            select(FinancialScore).where(FinancialScore.model_version == ai_engine.MODEL_VERSION)
        ).all()
    for row in rows:
        if row.created_at.year == year and row.created_at.month == month and row.financial_score is not None:
            previous = latest.get(row.user_id)
            if previous is None or row.created_at > previous.created_at:
                latest[row.user_id] = row
    return [r.financial_score for r in latest.values()], [r.data_confidence for r in latest.values()]


def monitor(reference: str, recent: str) -> dict:
    ref_scores, ref_conf = _period_values(reference)
    new_scores, new_conf = _period_values(recent)
    if not ref_scores or not new_scores:
        return {"reference": reference, "recent": recent, "overall": "INSUFFICIENT_DATA",
                "counts": {"reference": len(ref_scores), "recent": len(new_scores)},
                "action": "Pas assez de scores enregistrés sur l'une des périodes."}
    out = report(
        {"score": ref_scores, "characteristics": {"data_confidence": ref_conf}},
        {"score": new_scores, "characteristics": {"data_confidence": new_conf}},
    )
    return {"reference": reference, "recent": recent,
            "counts": {"reference": len(ref_scores), "recent": len(new_scores)}, **out}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="PSI/CSI of stored TrustScore scores")
    parser.add_argument("--reference", required=True, help="YYYY-MM")
    parser.add_argument("--recent", required=True, help="YYYY-MM")
    args = parser.parse_args(argv)
    result = monitor(args.reference, args.recent)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result["overall"] == "REVALIDATE" else 0


if __name__ == "__main__":
    sys.exit(main())
