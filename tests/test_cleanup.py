import os
import time

from server.cleanup import cleanup
from server.storage.db import connect, recreate_database


def test_cleanup_removes_old_reports_and_leftover_temp_databases(database, tmp_path):
    old, new = tmp_path / "drift-2026-09-01.html", tmp_path / "drift-2026-11-01.html"
    for p in (old, new):
        p.write_text("x")
    os.utime(old, (time.time() - 40 * 86400,) * 2)
    recreate_database("lunch_gate_dead_new", template="template0")  # 관문 도중 죽어 남은 DB
    r = cleanup(tmp_path)
    assert r["reports"] == 1 and not old.exists() and new.exists()
    assert r["databases"] == ["lunch_gate_dead_new"]
    conn = connect()
    assert not conn.execute("SELECT 1 FROM pg_database WHERE datname = 'lunch_gate_dead_new'").fetchall()
    conn.close()
