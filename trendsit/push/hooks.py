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


# 알림 문구(2026-12-02 실기 확인 반영): 아이폰은 제목 / "from trends:IT"(홈 화면 앱 이름, iOS가 붙임) / 본문 세 줄로 보인다.
# 앱 이름이 따로 붙으므로 제목에 워드마크를 또 쓰지 않는다. 관리 화면 알림 미리보기와 같은 문구
BRIEF_TITLE = "이번 주 브리핑이 도착했습니다"
FAIL_TITLE = "밤 실행 실패"
STEP = {"collect": "수집", "filter": "필터", "summarize": "요약", "plan": "계획", "deep_text": "본문 분석", "video": "영상",
        "repo_analyze": "레포 분석", "weekly": "주간 발행"}  # 관리 화면 실행 기록(runs.js NAME)과 같은 이름


def _topic_count(conn: Any, week: str) -> int | None:
    """그 주 현재판에서 목록에 보이는 토픽 수(export와 같은 조건: 작성 실패·페이지 없음·숨김 제외). 못 구하면 None."""
    try:
        r = conn.execute("SELECT COUNT(*) FROM topics t JOIN weeks w ON w.current_run_id=t.run_id WHERE w.week=? "
                         "AND t.status!='failed' AND NOT t.hidden AND EXISTS (SELECT 1 FROM topic_pages p "
                         "WHERE p.run_id=t.run_id AND p.topic_id=t.topic_id)", (week,)).fetchone()
        return int(r[0]) if r and r[0] else None
    except Exception:  # noqa: BLE001 - 수는 덧붙임일 뿐
        return None


def brief_payload(week: str, conn: Any = None, tag: str | None = None) -> dict[str, Any]:
    """브리핑 도착 알림: 제목 BRIEF_TITLE, 본문 '11월 4주차 · 토픽 17개'(수를 못 구하면 주차만). 누르면 그 주차 목록."""
    from ..brief.evidence import week_label  # 사이트와 같은 주차 이름('11월 4주차')

    n = _topic_count(conn, week) if conn is not None else None
    body = week_label(week)[0] + (f" · 토픽 {n}개" if n else "")
    return _send_mod.payload(BRIEF_TITLE, body, f"/week/{week.lower()}/", tag or f"week-{week}")  # 주차 경로는 export.week_id(소문자)


def latest_brief_payload(conn: Any, tag: str = "test") -> dict[str, Any] | None:
    """가장 최근 발행 주의 브리핑 알림(관리 화면 시험 알림·미리보기용). 발행된 주가 없으면 None."""
    r = conn.execute("SELECT week FROM weeks WHERE status='published' AND current_run_id IS NOT NULL ORDER BY week DESC LIMIT 1").fetchone()
    return brief_payload(r[0], conn, tag) if r else None


def published(cfg: Any, week: str, conn: Any = None) -> None:
    """weekly publish 성공 직후. 알림을 누르면 그 주차 페이지."""
    try:
        p = cfg.push
        data = brief_payload(week, conn)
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
        data = _send_mod.payload(FAIL_TITLE, f"{md} 수집 · {names}", "/admin/runs/", f"nightly-{day}")
    except Exception as e:  # noqa: BLE001
        print(f"알림 실패(무시): {type(e).__name__}"[:300], file=sys.stderr)
        return
    _fire(p.on_nightly_failure, p.vapid_subject, data)
