"""T17 — the profile fixes the calendar, never the points (CONCEPTION.md P7)."""

import pytest

from app.modules.scoring import ai_engine as engine
from app.modules.trust.mocks import get_trust_summary
from app.modules.wallet.mocks import get_financial_summary
from app.shared.constants import BAYA_ID

SECTORS = ["Artisanat", "Infirmière", "Salarié", "étudiant", "Élevage", "olives", "habillement"]


class Profile:
    def __init__(self, sector):
        self.sector = sector


@pytest.mark.parametrize("sector", SECTORS)
def test_t17_same_behaviour_same_score_and_confidence(sector):
    fs = get_financial_summary(BAYA_ID)
    trust = get_trust_summary(BAYA_ID)
    reference = (
        engine.predict_credit_score(engine.extract_features(fs, Profile("Artisanat"))),
        engine.calculate_data_confidence(fs, trust, Profile("Artisanat")),
    )
    assert (
        engine.predict_credit_score(engine.extract_features(fs, Profile(sector))),
        engine.calculate_data_confidence(fs, trust, Profile(sector)),
    ) == reference
