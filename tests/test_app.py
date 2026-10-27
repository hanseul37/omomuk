from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from lunch.storage.db import connect

APP = str(Path(__file__).resolve().parents[1] / "src" / "lunch" / "ui" / "app.py")


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    monkeypatch.setenv("LUNCH_DB_PATH", str(path))
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    return path


def test_negotiate_then_feedback(db):
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    at.text_input(key="note_u_jihoon").input("해장 필요")
    at.button[0].click().run()
    assert not at.exception and not at.error
    assert any("lunch-result" in m.value for m in at.markdown)
    assert len(at.chat_message) >= 3

    radios = [r for r in at.radio if r.key.startswith("fb_")]
    assert len(radios) == 3
    radios[0].set_value(4)
    at.button[1].click().run()
    assert not at.exception
    conn = connect(db)
    assert conn.execute("SELECT COUNT(*) FROM feedback").fetchone()[0] == 1
    assert conn.execute("SELECT note FROM daily_notes").fetchone()[0] == "해장 필요"


def test_needs_two_participants(db):
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.multiselect[0].set_value(["u_sua"])
    at.button[0].click().run()
    assert at.warning and not at.chat_message
