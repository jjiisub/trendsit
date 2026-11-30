"""관리 서버 명령(COMMON 9장: 스펙별 파일의 register): admin serve."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any


def cmd_serve(args: argparse.Namespace) -> int:
    from .admin.server import serve

    serve(args.port, Path(args.admin_dir) if args.admin_dir else None, Path(args.db) if args.db else None)
    return 0


def register(sub: Any) -> None:
    a = sub.add_parser("admin", help="관리 서버(/admin/, 127.0.0.1만)")
    asub = a.add_subparsers(dest="admin_cmd", required=True)
    s = asub.add_parser("serve", help="관리 서버 실행. Access 설정이 필요(로컬 개발만 TRENDSIT_ADMIN_INSECURE_NO_ACCESS=1)")
    s.add_argument("--port", type=int, default=8790)
    s.add_argument("--admin-dir", help="사용자 설정 폴더(기본 TRENDSIT_ADMIN_DIR 또는 data/admin)")
    s.add_argument("--db", help="읽기 전용으로 열 DB(기본 data/trendsit.db)")
    s.set_defaults(fn=cmd_serve)
