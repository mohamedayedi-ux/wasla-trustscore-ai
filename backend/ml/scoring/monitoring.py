"""Production monitoring of TrustScore (MODEL_CARD.md §10) — offline CLI.

The implementation lives in app/modules/scoring/stability.py (also used at runtime by
`python -m app.modules.scoring.monitor`, which reads the stored scores).

CLI (from backend/):  python ml/scoring/monitoring.py reference.json recent.json
Each file: {"score": [..], "characteristics": {"name": [..], ...}}
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.modules.scoring.stability import (  # noqa: E402,F401
    ANALYSE,
    EPS,
    STABLE,
    Indicator,
    level,
    psi,
    report,
)

if __name__ == "__main__":
    ref_path, recent_path = sys.argv[1:3]
    with open(ref_path, encoding="utf-8") as a, open(recent_path, encoding="utf-8") as b:
        print(json.dumps(report(json.load(a), json.load(b)), indent=2, ensure_ascii=False))
