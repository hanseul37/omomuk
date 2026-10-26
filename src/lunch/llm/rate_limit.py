import time


class RateLimiter:
    """호출 간격을 60/rpm 초 이상으로 벌린다 (NVIDIA 무료 등급 약 40 RPM)."""

    def __init__(self, rpm: float):
        self.interval = 60.0 / rpm
        self.next_at = 0.0

    def wait(self) -> None:
        now = time.monotonic()
        if self.next_at > now:
            time.sleep(self.next_at - now)
        self.next_at = max(now, self.next_at) + self.interval
