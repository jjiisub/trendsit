"""ops가 부르는 알림 훅. ops.yaml `push`(기본 모두 꺼짐)로 켜고 끈다.

훅은 예외(Exception)를 올리지 않고 None을 돌려준다: 발행·nightly의 상태·종료 코드를 바꾸지 않는다(C-8과 같은 원칙).
결과는 stderr 한 줄(ops 로그에 남음).
"""

from __future__ import annotations

import sys
from typing import Any

from . import send as _send_mod


def _send(data: dict[str, Any], subject: str) -> _send_mod.Result:  # 테스트가 바꿔 끼우는 자리
    return _send_mod.send_all(data, subject=subject)


def _fire(enabled: bool, subject: str, data: dict[str, Any]) -> None:
    if not enabled:
        return
    try:
        res = _send(data, subject)
        print(f"알림: {res.line()}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001 - 훅 실패는 삼킨다(SIGTERM의 SystemExit는 그대로 올려 ops가 끝나게)
        print(f"알림 실패(무시): {type(e).__name__}: {e}"[:300].replace("\n", " "), file=sys.stderr)


def published(cfg: Any, week: str) -> None:
    """weekly publish 성공 직후. 알림을 누르면 그 주차 페이지."""
    try:
        p = cfg.push
        data = _send_mod.payload(f"TrendsIT {week}", "새 주간 브리핑 발행", f"/week/{week.lower()}/", f"week-{week}")  # 주차 경로는 export.week_id(소문자)
    except Exception as e:  # noqa: BLE001
        print(f"알림 실패(무시): {type(e).__name__}"[:300], file=sys.stderr)
        return
    _fire(p.on_publish, p.vapid_subject, data)


def nightly_failed(cfg: Any, status: str, bad: list[dict[str, Any]], day: str) -> None:
    """nightly가 ok가 아닐 때(partial·failed). 알림을 누르면 실행 기록."""
    try:
        p = cfg.push
        names = ", ".join(dict.fromkeys(str(s.get("name")) for s in bad)) or status
        data = _send_mod.payload("TrendsIT 밤 실행 실패", f"{day} 실패 단계 {len(bad)}개: {names}", "/admin/runs/", f"nightly-{day}")
    except Exception as e:  # noqa: BLE001
        print(f"알림 실패(무시): {type(e).__name__}"[:300], file=sys.stderr)
        return
    _fire(p.on_nightly_failure, p.vapid_subject, data)
