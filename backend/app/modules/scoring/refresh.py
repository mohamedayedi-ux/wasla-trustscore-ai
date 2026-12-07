"""Monthly batch refresh of scores (CONCEPTION §12.2, MODEL_CARD §10).

Run from backend/ (e.g. monthly cron, or after a Mufti announcement / recalibration):
    python -m app.modules.scoring.refresh

Every customer is recomputed; a new version is stored only when the result changed or the
stored score is older than 31 days. One user's failure is reported and never hidden; the
command exits with status 1 if any user failed.
"""

from __future__ import annotations

import json
import sys
from datetime import date

from sqlalchemy import select

from app.core.database import SessionLocal, utcnow
from app.core.models import User
from app.shared.enums import UserRole


def refresh_all(today: date | None = None) -> dict:
    from . import service

    today = today or utcnow().date()
    with SessionLocal() as db:
        user_ids = list(db.scalars(select(User.id).where(User.role == UserRole.CUSTOMER)))
    counts = {"created": 0, "updated": 0, "unchanged": 0, "failed": 0}
    failures = []
    for user_id in user_ids:
        try:
            _, outcome = service.refresh(user_id, today=today)
            counts[outcome] += 1
        except Exception as error:  # noqa: BLE001 — reported, never swallowed silently
            counts["failed"] += 1
            failures.append({"user_id": str(user_id), "error": type(error).__name__})
    return {"date": today.isoformat(), "users": len(user_ids), **counts, "failures": failures}


def main() -> int:
    report = refresh_all()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
