from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def sample_data(monkeypatch):
    # 실제 data/restaurants.json(카카오 가져오기 결과) 대신 고정 샘플로 테스트한다.
    monkeypatch.setenv("LUNCH_DATA_DIR", str(Path(__file__).parent / "data"))
