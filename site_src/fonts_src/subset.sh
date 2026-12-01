#!/usr/bin/env bash
# Pretendard 원본(이 폴더) → 사이트 글꼴 조각(../static/fonts). 빌드는 조각만 복사한다(표준 라이브러리만, 글꼴 도구 불필요).
# 굵기마다 두 조각: core = core-hangul.txt의 한글(만든 때 사이트 전체에 쓰인 한글) + 라틴·문장부호·화살표 등,
# rest = 나머지 KS X 1001 한글 2350자 중 core에 없는 것(CSS unicode-range U+AC00-D7A3, core에 없는 글자가 나올 때만 받음).
# 다시 만들 때(새 글자가 많이 늘었을 때): core-hangul.txt를 갱신하고 이 스크립트를 실행한다. 필요: uv(uvx), 네트워크(fonttools 받기)
set -euo pipefail
cd "$(dirname "$0")"
OUT=../static/fonts
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
python3 - "$TMP" <<'PY'
import pathlib, sys
tmp = pathlib.Path(sys.argv[1])
ks = []
for hi in range(0xB0, 0xC9):  # KS X 1001 한글 행
    for lo in range(0xA1, 0xFF):
        try:
            c = bytes([hi, lo]).decode("euc_kr")
        except UnicodeDecodeError:
            continue
        if "가" <= c <= "힣":
            ks.append(c)
core = set(pathlib.Path("core-hangul.txt").read_text(encoding="utf-8").strip())
(tmp / "core.txt").write_text("".join(sorted(core)), encoding="utf-8")
(tmp / "rest.txt").write_text("".join(c for c in ks if c not in core), encoding="utf-8")
PY
LATIN="U+0020-007E,U+00A0-00FF,U+0131,U+0152-0153,U+02C6,U+02DA,U+02DC,U+2010-2027,U+2030-205E,U+2070-209F,U+20A9,U+20AC,U+2122,U+2190-21FF,U+2200-22FF,U+2460-24FF,U+25A0-25FF,U+3000-303F,U+3131-318E"
for w in Regular Medium; do
  uvx --from 'fonttools[woff]' pyftsubset "Pretendard-$w.woff2" --text-file="$TMP/core.txt" --unicodes="$LATIN" \
    --flavor=woff2 --layout-features='*' --output-file="$OUT/Pretendard-$w.core.woff2"
  uvx --from 'fonttools[woff]' pyftsubset "Pretendard-$w.woff2" --text-file="$TMP/rest.txt" \
    --flavor=woff2 --layout-features='*' --output-file="$OUT/Pretendard-$w.rest.woff2"
done
ls -l "$OUT"
