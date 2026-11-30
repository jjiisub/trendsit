"""관련성 벤치의 로컬 모델 추론(리랭커·글 임베딩)만 채운다. 시간 창 안에서만 새 묶음을 시작하고, 끝나면 종료한다(이어 하기).

    uv run python -m eval.relevance_bench_local            # 00:00~01:40, 02:50~07:00(한국 시간)에만 계산
    → 결과는 벤치 캐시(/tmp/trendsit_relevance_bench, --cache)에 쌓이고, 그 뒤 eval.relevance_bench가 캐시만 읽어 채점한다

- 종료 코드: 0 다 채움 / 3 시간 창 밖이라 멈춤(다시 실행하면 남은 것부터) / 1 오류
- 대상: 키워드 표현 실험의 리랭커 두 벌(이름만, 자동 확장 1회차, 각 200건 × 13쌍). 사람 정의 리랭커와 글 임베딩은 이미 캐시에 있다
- 글 10건(130쌍, 30초~1분)마다 저장하고 시간 창을 다시 본다
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import relevance_bench as rb
from . import relevance_bench_reps as reps


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="관련성 벤치 로컬 추론 채우기(시간 창 보호)")
    ap.add_argument("--data", type=Path, default=rb.DATA)
    ap.add_argument("--cache", type=Path, default=rb.CACHE)
    ap.add_argument("--ignore-window", action="store_true", help="시간 창을 무시(사용자가 허락했을 때만)")
    a = ap.parse_args(argv)
    if a.ignore_window:
        rb.WINDOWS = ((0, 0, 24, 0),)  # in_window가 읽는 모듈 값
    items, snap = rb.load_items(a.data)
    b = rb.Bench(items, snap, rb.Cache(a.cache), a.data / "criteria" / "relevance_v1.md", local="run")
    docs200 = {r["id"]: rb.doc_of(r, True, b.flt.doc_chars) for r in items}
    full = {r["id"]: rb.doc_of(r, False, b.flt.doc_chars) for r in snap.values()}
    crit = list(rb.rv2.criteria_interests(b.v2).values())
    todo = [("임베딩 full", lambda: b.embed("full", full, crit))]  # 캐시에 있으면 계산 없음
    for rep in reps.make_reps(b.kw0, b.v2, b.flt.interests):
        name = {"human": "crit", "name": "rep_name", "auto1": "rep_auto1"}.get(rep.key)
        if name:
            todo.append((f"리랭커 {name}", lambda name=name, rep=rep: b.rerank(name, docs200, rep.queries)))
    for what, fn in todo:
        try:
            fn()
            print(f"완료: {what}", file=sys.stderr)
        except reps.OutsideWindow as e:
            print(f"시간 창 밖(00:00~01:40, 02:50~07:00)이라 멈춤: {e}. 다시 실행하면 남은 것부터", file=sys.stderr)
            return 3
    print("로컬 추론 모두 캐시에 있음. 채점: uv run python -m eval.relevance_bench --gold <gold.csv> --llm claude,qwen",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
