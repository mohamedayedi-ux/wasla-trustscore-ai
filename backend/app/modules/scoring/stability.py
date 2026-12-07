"""Population / characteristic stability (PSI, CSI) — runtime copy used by production monitoring.

Thresholds (industry practice): < 0.10 stable · 0.10–0.25 analyse · ≥ 0.25 revalidate.
`ml/scoring/monitoring.py` re-exports these functions for offline use.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

STABLE, ANALYSE = 0.10, 0.25
EPS = 1e-6


def _edges(reference: list[float], bins: int) -> list[float]:
    values = sorted(v for v in reference if v is not None)
    if not values:
        raise ValueError("empty reference population")
    cuts = []
    for k in range(1, bins):
        idx = min(len(values) - 1, int(k * len(values) / bins))
        cuts.append(values[idx])
    return sorted(set(cuts))


def _shares(values: list[float], edges: list[float]) -> list[float]:
    counts = [0] * (len(edges) + 1)
    present = [v for v in values if v is not None]
    for v in present:
        i = 0
        while i < len(edges) and v >= edges[i]:
            i += 1
        counts[i] += 1
    n = max(1, len(present))
    return [c / n for c in counts]


def psi(reference: list[float], recent: list[float], bins: int = 10) -> float:
    """Σ (recent − ref) × ln(recent / ref) over reference-quantile bins."""
    edges = _edges(reference, bins)
    ref, new = _shares(reference, edges), _shares(recent, edges)
    return round(sum((n - r) * math.log(max(n, EPS) / max(r, EPS)) for r, n in zip(ref, new)), 4)


def level(value: float) -> str:
    if value < STABLE:
        return "STABLE"
    if value < ANALYSE:
        return "ANALYSE"
    return "REVALIDATE"


@dataclass
class Indicator:
    name: str
    value: float
    level: str


def report(reference: dict, recent: dict) -> dict:
    """PSI of the score + CSI of each characteristic, with action levels."""
    indicators = [Indicator("score_psi", v := psi(reference["score"], recent["score"]), level(v))]
    for name, ref_values in reference.get("characteristics", {}).items():
        if name in recent.get("characteristics", {}):
            v = psi(ref_values, recent["characteristics"][name])
            indicators.append(Indicator(f"csi_{name}", v, level(v)))
    worst = max(indicators, key=lambda i: i.value)
    return {
        "indicators": [asdict(i) for i in indicators],
        "overall": worst.level,
        "action": {
            "STABLE": "Aucune action.",
            "ANALYSE": "Analyser la dérive (population, données, saison) et documenter.",
            "REVALIDATE": "Revalider le modèle avant usage ; prévenir le comité de validation.",
        }[worst.level],
    }
