"""키워드 이름만으로 정의·구분·별칭을 LLM이 만든다(기획 121 R 추가 질문 (b) "이름 + 자동 확장").

    uv run python -m eval.keyword_expand --run 1      # → eval/fixtures/keyword_expand/run1.json
    uv run python -m eval.keyword_expand --run 2      # 같은 프롬프트로 한 번 더(실행마다 달라지는 정도를 잰다)

- 입력은 config/keywords.yaml의 canonical 이름뿐(사람이 쓴 별칭·정의·기준 문서는 넣지 않는다). 다른 키워드 이름은 경계용으로 보인다
- 키워드당 Claude 1회(키체인 claude-api-key-aiclass → claude-api-key). 결과는 파일에 저장해 재사용한다(이미 있으면 부르지 않음)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from trendsit.core import config

from .llm_clients import AnthropicClient
from .llm_label import with_backoff

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "eval" / "fixtures" / "keyword_expand"
MODEL = "claude-opus-5-5"

SYSTEM = """너는 기술 동향 브리핑 시스템의 키워드 설정 도우미다. 사용자는 관심 키워드의 이름만 입력했다.
이 이름으로 수집한 글이 그 키워드에 해당하는지 판정할 때 쓸 내부 설정을 만든다.

만들 것:
- definition: 이 키워드가 다루는 주제를 한 문장(80자 안팎)으로. 주제의 범위를 구체적인 하위 주제로 적는다
- include: 해당하는 글의 예 2~4개(짧은 구, 쉼표로)
- exclude: 이름은 비슷하지만 해당하지 않는 글의 예 2~4개(키워드 낱말이 언급만 되는 글, 홍보·고객 사례 등 경계)
- aliases: 글에서 이 주제를 가리키는 표기. 한국어 표기와 영어 표기를 모두, 대표 제품·기술 이름 포함, 5~15개.
  흔한 일반 낱말(기술, 데이터, 서비스 등)은 넣지 않는다. 다른 키워드의 주제를 가리키는 낱말은 넣지 않는다

다른 키워드 이름이 함께 주어진다. 범위가 겹치면 이 키워드에 고유한 쪽으로 좁힌다."""

# 후속 3: "좁히지 말고 넓게, 해당 안 하는 글은 시스템 공통 규칙에 맡김". include는 사용자가 눌러 고를 후보 목록
SYSTEM_WIDE = """너는 기술 동향 브리핑 시스템의 키워드 설정 도우미다. 사용자는 관심 키워드의 이름만 입력했다.
이 이름으로 수집한 글이 그 키워드에 해당하는지 판정할 때 쓸 내부 설정 초안을 만든다. 사용자는 초안을 보고 항목을 눌러
빼거나 뒤집기만 한다(글을 새로 쓰지 않는다). 그래서 빠뜨리지 않는 것이 좁게 쓰는 것보다 중요하다.

만들 것:
- definition: 이 키워드가 다루는 주제를 넓게 한 문장(80자 안팎). 다른 키워드와 겹쳐도 좁히지 않는다
- include: 해당하는 글의 하위 주제 후보 6~10개(짧은 구, 쉼표로). 사람에 따라 넣을 수도 뺄 수도 있는 경계 주제(회사 경영진 사건,
  규제·정책, 연구 결과, 사용기 등 이 키워드에 걸칠 수 있는 것)도 후보로 넣는다
- exclude: 이 키워드에만 해당하는 '해당 안 하는 글' 1~3개만. 홍보·고객 사례, 행사·채용, 언급만 있는 글, 주가만 다루는 글,
  AI와 무관한 글은 시스템 공통 규칙이 이미 거르므로 적지 않는다
- aliases: 글에서 이 주제를 가리키는 표기. 한국어·영어 모두, 대표 제품·기술 이름 포함, 5~15개. 흔한 일반 낱말은 넣지 않는다"""

SCHEMA = {
    "type": "object",
    "properties": {
        "definition": {"type": "string"},
        "include": {"type": "string"},
        "exclude": {"type": "string"},
        "aliases": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["definition", "include", "exclude", "aliases"],
    "additionalProperties": False,
}


def expand(names: dict[str, str], call: Any, system: str = SYSTEM) -> dict[str, dict[str, Any]]:
    out = {}
    for kid, name in names.items():
        others = ", ".join(n for k, n in names.items() if k != kid)
        user = f"키워드 이름: {name}\n다른 키워드: {others}"
        rep = with_backoff(lambda u=user: call(system, u, SCHEMA))
        obj = json.loads(rep.text)
        obj["aliases"] = [a.strip() for a in obj["aliases"] if a and a.strip()]
        obj["_cost_usd"] = round(rep.cost_usd, 6)
        out[kid] = obj
        print(f"{kid}: {obj['definition'][:60]} | 별칭 {len(obj['aliases'])}개", file=sys.stderr)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="키워드 이름 → 정의·별칭 자동 확장")
    ap.add_argument("--run", type=int, default=1)
    ap.add_argument("--out-dir", type=Path, default=OUT_DIR)
    ap.add_argument("--prompt", default="narrow", choices=["narrow", "wide"], help="wide = 후속 3의 넓게 쓰기")
    a = ap.parse_args(argv)
    path = a.out_dir / f"run{a.run}.json"
    if path.exists():
        print(f"이미 있음: {path}")
        return 0
    kw = config.load("keywords.yaml")
    names = {k.id: k.canonical for k in kw.keywords}
    client = AnthropicClient(MODEL, effort="low", max_tokens=3000, log=lambda s: print(s, file=sys.stderr))
    system = SYSTEM_WIDE if a.prompt == "wide" else SYSTEM
    res = expand(names, client.call, system)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"model": MODEL, "system": system, "keywords": res}, ensure_ascii=False, indent=1) + "\n",
                    encoding="utf-8")
    print(f"저장: {path} (${sum(v['_cost_usd'] for v in res.values()):.4f})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
