"""치환 뒤 남은 음차 탐지(용어 표기 조합 (d)-4, 2026-11-30, LLM 0원).

사전(brief.yaml aliases.transliteration)으로 고친 뒤에도 남은 한글 표기와, 일반 낱말과 겹쳐 치환하지 않는 낱말(aliases.term_watch)을
페이지 글자(제목·요약·절 제목·단락·시각 요소, 인용문·코드·URL 밖)에서 찾는다.
- 근거(원문·제목)에 그 영문 표기가 있으면 수정 이슈(format, 작성 루프에서 수정자에게 감)
- 최종판에 남은 것은 모두 사유 기록 origin=term(type term_en: 근거에 영문 있음 / term_ko: 근거에 한글뿐 → 사전 후보).
  관리 화면 '표기 확인'으로만 보이고 공개 배지가 아니다(check_records.is_public은 critic·critic_fail만)
"""

from __future__ import annotations

import re
from typing import Any

from ..core.artifacts_brief import Issue, TopicPage
from ..core.config_brief import BriefConfig
from . import check_records as cr
from .aliases import strip_protected, word_patterns
from .checks import _CANON_SKIP, _canon_slots
from .evidence import EvidenceItem


def page_strings(page: TopicPage) -> list[tuple[str, str]]:
    """(위치, 글자): 정본 정리 대상 칸 + 머리 타일·절 시각 요소·슬라이드 캡션의 글자(refs 등 식별자 칸 제외)."""
    out = list(_canon_slots(page))

    def walk(loc: str, x: Any) -> None:
        if isinstance(x, str):
            out.append((loc, x))
        elif isinstance(x, list):
            for v in x:
                walk(loc, v)
        elif isinstance(x, dict):
            for k, v in x.items():
                if k not in _CANON_SKIP:
                    walk(loc, v)
    d = page.model_dump()
    for i, t in enumerate(d["head_tiles"]):
        walk(f"head_tiles[{i}]", t)
    for i, s in enumerate(d["sections"]):
        for k in ("bars", "table", "tiles", "events"):
            walk(f"sections[{i}].{k}", s[k])
        walk(f"sections[{i}].slide", s["slide_caption"])
    return out


def hits(page: TopicPage, cfg: BriefConfig) -> list[tuple[str, str, str]]:
    """(위치, 한글 표기, 영문) 중복 없이. 사전 낱말이 남은 것과 탐지 전용 낱말."""
    pats = word_patterns({**cfg.aliases.transliteration, **cfg.aliases.term_watch})
    out: dict[tuple[str, str, str], None] = {}
    for loc, text in page_strings(page):
        bare = strip_protected(text)
        for pat, en in pats:
            for m in pat.finditer(bare):
                out[(loc, m.group(), en)] = None
    return list(out)


def evidence_text(pack: dict[str, list[EvidenceItem]]) -> str:
    return " ".join(f"{it.source.get('title') or ''} {it.text}" for items in pack.values() for it in items)


def has_english(en: str, text: str, cfg: BriefConfig) -> bool:
    """근거에 영문 표기가 있는가. 탐지 전용 낱말(Meta·Pi 등)은 대소문자까지 맞아야(meta·pi는 일반 낱말)."""
    flags = 0 if en in cfg.aliases.term_watch else re.IGNORECASE
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(en)}(?![A-Za-z])", text, flags) is not None


def issues(page: TopicPage, pack: dict[str, list[EvidenceItem]], cfg: BriefConfig) -> list[Issue]:
    ev = evidence_text(pack)
    return [Issue(loc=loc, type="format", evidence_id=None, comment=f"{loc}의 '{ko}'는 근거에 영문 표기 '{en}'가 있음",
                  hint=f"회사·제품·모델 이름이면 '{en}'로(한 글 안에서 한 표기), 일반 낱말이면 그대로")
            for loc, ko, en in hits(page, cfg) if has_english(en, ev, cfg)]


def records(page: TopicPage, ev_text: str, cfg: BriefConfig) -> list[dict[str, Any]]:
    """최종판에 남은 음차 → 관리용 기록(still_present=True, 공개 아님)."""
    out = []
    for loc, ko, en in hits(page, cfg):
        if has_english(en, ev_text, cfg):
            out.append(cr.record(loc, "term", "term_en", f"표기 확인: '{ko}' → 근거 영문 '{en}'", sub_loc=loc))
        else:
            out.append(cr.record(loc, "term", "term_ko", f"표기 확인: '{ko}'(근거에 한글뿐, 사전 후보 '{en}')", sub_loc=loc))
    return out
