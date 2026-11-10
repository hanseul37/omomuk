"""알림: Microsoft Teams Workflows 웹훅으로 Adaptive Card를 보낸다.

받는 곳은 둘이다. 웹훅 주소만 바꾸면 개인 채팅 ↔ 팀 채널을 옮길 수 있다.
  team  협상 결과처럼 팀원이 볼 것        LUNCH_NOTIFY_TEAM_URL
  ops   실패·이상처럼 운영자가 볼 것       LUNCH_NOTIFY_OPS_URL
주소가 없으면 로그만 남긴다. 알림이 실패해도 본 작업(협상·재학습)은 멈추지 않는다.
"""
import os
import sys

import httpx

URL_ENV = {"team": "LUNCH_NOTIFY_TEAM_URL", "ops": "LUNCH_NOTIFY_OPS_URL"}


def card(title: str, lines: list[str], level: str = "info") -> dict:
    """Workflows 'Send webhook alerts' 템플릿이 받는 형식: message + Adaptive Card 첨부."""
    color = {"info": "Default", "good": "Good", "warn": "Warning", "error": "Attention"}[level]
    body = [{"type": "TextBlock", "text": title, "weight": "Bolder", "size": "Medium", "color": color, "wrap": True}]
    body += [{"type": "TextBlock", "text": line, "wrap": True, "spacing": "Small"} for line in lines]
    return {"type": "message", "attachments": [{
        "contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None,
        "content": {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard",
                    "version": "1.4", "body": body}}]}


def notify(to: str, title: str, lines: list[str] = (), level: str = "info", client: httpx.Client | None = None,
           team: str | None = None) -> bool:
    """보냈으면 True. 주소가 없거나 실패하면 False (로그만).
    팀 채널은 팀 설정에서 등록한 웹훅으로, 없으면 기본 팀만 .env의 LUNCH_NOTIFY_TEAM_URL로 간다."""
    if to == "team" and team:
        from server.teams import notify_url
        url = notify_url(team)
    else:
        url = os.environ.get(URL_ENV[to])
    if not url:
        print(f"[알림:{to}] {title} | {' / '.join(lines)}", file=sys.stderr)
        return False
    try:
        r = (client or httpx).post(url, json=card(title, list(lines), level), timeout=10)
        r.raise_for_status()
        return True
    except httpx.HTTPError as e:
        print(f"[알림 실패:{to}] {title}: {e}", file=sys.stderr)
        return False


def flow_failed(flow, flow_run, state) -> None:
    """Prefect flow의 on_failure·on_crashed 훅: 예약 작업이 실패하면 운영 채널로."""
    notify("ops", f"⚠️ {flow.name} 실패", [f"실행 {flow_run.name}", f"{state.type.value}: {state.message or ''}"[:500]],
           level="error")
