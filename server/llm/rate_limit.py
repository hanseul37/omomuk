import sys
import time


class RateLimiter:
    """호출 간격을 60/rpm 초 이상으로 벌린다 (NVIDIA 무료 등급 약 40 RPM). 이 프로세스 안에서만."""

    def __init__(self, rpm: float):
        self.interval = 60.0 / rpm
        self.next_at = 0.0

    def wait(self) -> None:
        now = time.monotonic()
        if self.next_at > now:
            time.sleep(self.next_at - now)
        self.next_at = max(now, self.next_at) + self.interval


# 다음 호출 가능 시각(ms)을 한 칸 예약하고 기다릴 시간을 돌려준다. 시각은 Redis 서버 시계라 프로세스끼리 어긋나지 않는다.
RESERVE = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local at = math.max(now, tonumber(redis.call('GET', KEYS[1]) or '0'))
redis.call('SET', KEYS[1], at + tonumber(ARGV[1]), 'PX', 120000)
return at - now
"""


class SharedRateLimiter:
    """워커·평가·API(한마디 해석)가 같은 API 키를 쓰므로 분당 한도를 Redis 하나로 나눠 쓴다.
    프로세스마다 따로 세면 합쳐서 한도를 넘어 429가 쏟아진다. Redis가 안 되면 이 프로세스만 센다."""

    def __init__(self, rpm: float, redis, key: str = "lunch:llm:next_at"):
        self.interval_ms = int(60000 / rpm)
        self.key, self.reserve = key, redis.register_script(RESERVE)
        self.local = RateLimiter(rpm)

    def wait(self) -> None:
        try:
            delay_ms = self.reserve(keys=[self.key], args=[self.interval_ms])
        except Exception as e:  # Redis가 잠깐 끊겨도 LLM 호출은 이어 간다
            print(f"공용 속도 제한(Redis)을 못 써서 이 프로세스만 셉니다: {e}", file=sys.stderr)
            self.local.wait()
            return
        time.sleep(delay_ms / 1000)


def make_limiter(rpm: float):
    """Redis가 닿으면 공용, 아니면 프로세스 안에서만 (로컬 개발에서 Redis 없이도 돈다)."""
    try:
        from redis import Redis

        from server.storage.db import redis_url
        r = Redis.from_url(redis_url(), socket_connect_timeout=2, socket_timeout=5)
        r.ping()
        return SharedRateLimiter(rpm, r)
    except Exception as e:
        print(f"Redis에 닿지 않아 LLM 속도 제한을 이 프로세스만 셉니다: {e}", file=sys.stderr)
        return RateLimiter(rpm)
