"""5단계 내 기기 알림(Web Push). 설계: docs/handoff/PUSH_설계.md

- store: 구독 저장·삭제·목록(JSON 파일 하나, 사용자 1명 · 기기 여러 대), 일회용 등록 코드
- send: VAPID 키 생성·발송(pywebpush, 선택 묶음 `push`). 404·410 구독 제거, 예외를 밖으로 내지 않음
- web: 어느 서버에든 붙일 수 있는 요청 처리기(`/admin/push/...`)와 등록 화면 HTML·JS
- hooks: ops(weekly 발행 성공, nightly 실패)가 부르는 훅. ops.yaml `push`로 켜고 끔(기본 꺼짐)

파일은 저장소 밖 `~/.config/trendsit/`(환경 변수 TRENDSIT_PUSH_DIR로 바꿈, 테스트는 임시 폴더).
"""

from __future__ import annotations

import os
from pathlib import Path


def push_dir() -> Path:
    return Path(os.environ.get("TRENDSIT_PUSH_DIR") or Path.home() / ".config" / "trendsit")
