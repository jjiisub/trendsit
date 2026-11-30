"""5단계 알림 명령: trendsit push keygen | list | remove | code | test | serve. 키 값은 출력하지 않는다."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any


def cmd_push(args: argparse.Namespace) -> int:
    from .push import push_dir, send, web
    from .push.store import Store

    d = push_dir()
    store = Store(d)
    if args.push_cmd == "keygen":
        try:
            path = send.generate_keys(d, force=args.force)
        except FileExistsError:
            print(f"이미 있음: {d / send.PRIVATE_FILE} (바꾸면 기존 구독이 모두 무효: --force)", file=sys.stderr)
            return 1
        print(f"VAPID 키 생성: {path}, {d / send.PUBLIC_FILE} (값은 출력 안 함)")
        return 0
    if args.push_cmd == "list":
        for s in store.list():
            print(f"{web._sub_id(s['endpoint'])}  {s.get('label') or '기기'}  {web.urlsplit(s['endpoint']).hostname}  {s.get('created_at', '')}")
        print(f"구독 {len(store.list())}개 ({store.path})")
        return 0
    if args.push_cmd == "remove":
        hit = [s["endpoint"] for s in store.list() if web._sub_id(s["endpoint"]) == args.id]
        for ep in hit:
            store.remove(ep)
        print(f"제거 {len(hit)}개")
        return 0 if hit else 1
    if args.push_cmd == "code":
        code, exp = store.issue_code()
        from datetime import datetime

        print(f"등록 코드 {code} (만료 {datetime.fromtimestamp(exp):%H:%M}, 1회용)")
        return 0
    if args.push_cmd == "test":
        from .core import config

        subject = config.load("ops.yaml").push.vapid_subject
        res = send.send_all(send.payload(args.title, args.body, args.path, "test"), store=store, directory=d, subject=subject)
        print(res.line())
        return 0 if res.sent and not res.failed else 1
    if args.push_cmd == "serve":
        web.serve(args.host, args.port, Path(args.site) if args.site else None, web.PushApp(store, key_dir=d))
        return 0
    return 2


def register(sub: Any) -> None:
    p = sub.add_parser("push", help="내 기기 알림(5단계): 키 생성, 구독 목록·제거, 등록 코드, 시험 발송, 로컬 서버")
    ps = p.add_subparsers(dest="push_cmd", required=True)
    k = ps.add_parser("keygen", help="VAPID 키 생성(~/.config/trendsit, TRENDSIT_PUSH_DIR). 값은 출력 안 함")
    k.add_argument("--force", action="store_true", help="기존 키를 바꿈(모든 구독 무효)")
    ps.add_parser("list", help="구독 목록")
    r = ps.add_parser("remove", help="구독 제거(list의 id)")
    r.add_argument("id")
    ps.add_parser("code", help="일회용 등록 코드 발급(10분, 1회용)")
    t = ps.add_parser("test", help="저장된 모든 기기에 시험 알림")
    t.add_argument("--title", default="TrendsIT 시험 알림")
    t.add_argument("--body", default="알림 수신 확인")
    t.add_argument("--path", default="/", help="알림을 누르면 열 사이트 안 경로")
    s = ps.add_parser("serve", help="로컬 확인용 서버: /admin/push/ + (선택) 정적 사이트")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8793)
    s.add_argument("--site", help="같이 내보낼 정적 사이트 폴더(예: site)")
    p.set_defaults(fn=cmd_push)
