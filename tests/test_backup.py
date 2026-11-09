from datetime import datetime

from server.backup import expired


def test_expired_keeps_recent_backups_only():
    keys = ["lunch/20261001-030000.dump", "lunch/20261020-030000.dump", "mlflow/20261019-030001.dump"]
    now = datetime(2026, 11, 3, 3, 0, 0)
    assert expired(keys, now) == ["lunch/20261001-030000.dump", "mlflow/20261019-030001.dump"]  # 14일 넘은 것만
    assert expired(keys, now, days=15) == ["lunch/20261001-030000.dump"]
    assert expired(keys, now, days=1) == keys
