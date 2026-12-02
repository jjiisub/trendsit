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


# 알림 문구(2026-12-02): 관리 화면 알림 미리보기·소개 장면과 같게. 제목은 워드마크, 본문은 짧은 명사형
TITLE = "trends:IT"
STEP = {"collect": "수집", "filter": "필터", "summarize": "요약", "plan": "계획", "deep_text": "본문 분석", "video": "영상",
        "repo_analyze": "레포 분석", "weekly": "주간 발행"}  # 관리 화면 실행 기록(runs.js NAME)과 같은 이름


def published(cfg: Any, week: str) -> None:
    """weekly publish 성공 직후. 알림을 누르면 그 주차 페이지."""
    try:
        from ..brief.evidence import week_label  # 사이트와 같은 주차 이름('11월 4주차')

        p = cfg.push
        data = _send_mod.payload(TITLE, f"이번 주 브리핑이 도착했습니다 · {week_label(week)[0]}", f"/week/{week.lower()}/", f"week-{week}")  # 주차 경로는 export.week_id(소문자)
    except Exception as e:  # noqa: BLE001
        print(f"알림 실패(무시): {type(e).__name__}"[:300], file=sys.stderr)
        return
    _fire(p.on_publish, p.vapid_subject, data)


def nightly_failed(cfg: Any, status: str, bad: list[dict[str, Any]], day: str) -> None:
    """nightly가 ok가 아닐 때(partial·failed). 알림을 누르면 실행 기록."""
    try:
        p = cfg.push
        names = ", ".join(dict.fromkeys(STEP.get(str(s.get("name")), str(s.get("name"))) for s in bad)) or status
        md = f"{int(day[5:7])}/{int(day[8:10])}" if len(day) >= 10 else day
        data = _send_mod.payload(TITLE, f"밤 실행 실패 · {md} {names}", "/admin/runs/", f"nightly-{day}")
    except Exception as e:  # noqa: BLE001
        print(f"알림 실패(무시): {type(e).__name__}"[:300], file=sys.stderr)
        return
    _fire(p.on_nightly_failure, p.vapid_subject, data)
