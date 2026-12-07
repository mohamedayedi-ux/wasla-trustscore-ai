from app.shared.contracts import ScoreResult
from app.shared.constants import BAYA_ID, MOHAMED_ID


def test_contract(client, auth):
    response = client.get(f"/api/scoring/{BAYA_ID}", headers=auth())
    assert response.status_code == 200, response.text
    body = response.json()
    value = body[0] if isinstance(body, list) else body
    assert ScoreResult.model_validate(value).is_mock is True
    assert client.get(f"/api/scoring/{MOHAMED_ID}", headers=auth()).status_code == 403
