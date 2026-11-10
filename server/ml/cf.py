"""음식 단위 협업 필터링: "이런 음식을 좋아한 사람은 저런 음식도 좋아한다"를 모든 팀의 별점에서 배운다.

식당이 아니라 음식(분류·태그)이 단위다. 팀마다 동네가 달라 식당은 겹치지 않아도, 국물·마라·샐러드 같은 말은 어디서나 같다.

  1. 사람 × 음식 표: 그 음식(분류·태그)이 든 식당에서 먹은 끼니의 별점 − 그 사람 평균 별점 (사람마다 후하고 짠 차이를 뺀다)
     별점이 적은 새 사람은 '좋아한다는 신호'로 채운다: 프로필에서 고른 분류·맛, 오늘의 취향에서 고른 종류·맛
     (프로필을 안 채운 새 사람도 아침에 오늘의 취향을 고르면 첫날부터 신호가 생긴다)
  2. 표를 낮은 차원으로 분해(SVD)해 다시 만든다: 비어 있던 칸이 비슷한 입맛의 다른 사람들 값으로 채워진다
  3. 피처 cf_score = 이 사람의 다시 만든 행에서 식당의 분류·태그 칸들의 평균
"""
from collections import defaultdict

import numpy as np

RANK = 4                 # 입맛 유형 수 (낮은 차원)
PROFILE_WEIGHT = 0.5     # 좋아한다는 신호의 가짜 별점 차이 (프로필에서 고름 = 1, 오늘의 취향은 고른 날의 비율)
MIN_USERS = 5            # 이보다 적은 사람으로는 패턴을 배우지 않는다


class TasteMap:
    """그날 이전 별점으로 만든 입맛 표. add로 하루씩 쌓고, fit 뒤 score로 읽는다."""

    def __init__(self, profiles: dict | None = None):
        # 사람 → {음식: 0~1 신호 세기}. 프로필에서 고른 것은 1, 오늘의 취향은 고른 날의 비율 (집합을 주면 모두 1)
        self.profiles = {u: likes if isinstance(likes, dict) else dict.fromkeys(likes, 1.0)
                         for u, likes in (profiles or {}).items()}
        self.user = defaultdict(lambda: [0.0, 0])      # 사람 → [별점 합, 끼니 수]
        self.meals: list[tuple[str, frozenset, float]] = []
        self.rows: dict[str, np.ndarray] = {}
        self.cols: dict[str, int] = {}

    def add(self, uid: str, items, sat: float) -> None:
        self.meals.append((uid, frozenset(items), sat))
        self.user[uid][0] += sat
        self.user[uid][1] += 1

    def fit(self) -> None:
        """지금까지 쌓은 끼니로 표를 다시 만든다 (하루에 한 번)."""
        mean = {u: s / n for u, (s, n) in self.user.items()}
        sums = defaultdict(lambda: [0.0, 0])
        for uid, items, sat in self.meals:
            for it in items:
                sums[(uid, it)][0] += sat - mean[uid]
                sums[(uid, it)][1] += 1
        likes = {u: (v if isinstance(v, dict) else dict.fromkeys(v, 1.0)) for u, v in self.profiles.items()}
        users = sorted(set(likes) | set(mean))
        items = sorted({it for _, it in sums} | {it for v in likes.values() for it in v})
        self.cols = {it: j for j, it in enumerate(items)}
        if len(mean) < MIN_USERS or not items:
            self.rows = {}
            return
        m = np.zeros((len(users), len(items)))
        for i, u in enumerate(users):
            mine = likes.get(u, {})
            for it, w in mine.items():
                m[i, self.cols[it]] = PROFILE_WEIGHT * w
            for it in items:
                s, n = sums.get((u, it), (0.0, 0))
                if n:  # 먹어 본 음식은 실제 별점 차이 (끼니가 적으면 좋아한다는 신호 쪽으로 당긴다)
                    m[i, self.cols[it]] = (s + PROFILE_WEIGHT * mine.get(it, 0.0)) / (n + 1)
        u_, s_, vt = np.linalg.svd(m, full_matrices=False)
        k = min(RANK, len(s_))
        rebuilt = (u_[:, :k] * s_[:k]) @ vt[:k]
        self.rows = {u: rebuilt[i] for i, u in enumerate(users)}

    def score(self, uid: str, items) -> float:
        """이 사람이 이 음식들(식당의 분류·태그)을 평소보다 얼마나 좋아할지. 모르면 0."""
        row = self.rows.get(uid)
        cols = [self.cols[it] for it in items if it in self.cols]
        if row is None or not cols:
            return 0.0
        return float(np.mean(row[cols]))
