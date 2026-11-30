"""배지 사유 기록(topics.checks_json, 2026-11-30 정책 (b)). 위치마다 {loc, sub_loc, origin, type, comment, still_present}.

- origin: code(코드 검사) / critic(검수자) / critic_fail(검수자 호출 실패) / visual_dropped(시각 요소를 지움) /
  limit(페이지 상한으로 뺌) / scrub(pack 밖 근거 id를 지움) / term(남은 음차 '표기 확인', term_check). 옛 형식(위치 문자열 목록)은
  legacy로 읽는다(하위 호환)
- 공개 표시: origin=critic이고 type이 사실 지적(PUBLIC_TYPES)이며 최종판 검수에서 남은 것(still_present), 또는 critic_fail.
  나머지는 관리 화면(실행 기록)에만
- 공개 위치는 지적된 단락·절 제목·요약·제목 끝(public_marks). 시각 요소를 가리킨 지적은 그 요소가 남아 있으면 절 제목 끝
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..core.artifacts_brief import TopicPage
from .revision import top_loc

ORIGINS = ("code", "critic", "critic_fail", "visual_dropped", "limit", "scrub", "term", "legacy")
PUBLIC_TYPES = ("number_mismatch", "unsupported", "overclaim")
_QUOTED = re.compile(r"'([^']+)'")
_PARA = re.compile(r"^sections\[(\d+)\]\.paragraphs\[(\d+)\]$")
_HEAD = re.compile(r"^sections\[(\d+)\]\.heading$")
_SEC = re.compile(r"^sections\[(\d+)\](?:\.(bars|table|events|tiles|slide|slide_caption|video_secs)\b.*)?$")


def record(loc: str, origin: str, type_: str | None = None, comment: str = "", sub_loc: str | None = None,
           still_present: bool = True) -> dict[str, Any]:
    return {"loc": top_loc(loc) if loc else loc, "sub_loc": sub_loc, "origin": origin, "type": type_,
            "comment": comment[:300], "still_present": still_present}


def from_issue(issue: Any, origin: str, still_present: bool = True) -> dict[str, Any]:
    d = issue if isinstance(issue, dict) else issue.model_dump()
    return record(d["loc"], origin, d.get("type"), d.get("comment") or "", sub_loc=d["loc"].strip(), still_present=still_present)


def repeat_key(issue: Any) -> tuple[str, str, str]:
    """같은 이슈 반복 판정 키: (하위 위치, 유형, 수치 값). 수치 값은 코드 수치 반려 문구의 첫 따옴표 값('1.8' 등)."""
    d = issue if isinstance(issue, dict) else issue.model_dump()
    value = ""
    if d.get("type") == "number_mismatch" and (m := _QUOTED.search(d.get("comment") or "")):
        value = m.group(1)
    return (d["loc"].strip(), d.get("type") or "", value)


def load(raw: str | None) -> list[dict[str, Any]]:
    """checks_json → 기록 목록. 옛 형식(위치 문자열 목록)은 origin=legacy(사유 모름, 공개 안 함)."""
    data = json.loads(raw or "[]")
    return [record(x, "legacy") if isinstance(x, str) else x for x in data]


def dump(records: list[dict[str, Any]]) -> str:
    return json.dumps(records, ensure_ascii=False)


def is_public(r: dict[str, Any]) -> bool:
    if r.get("origin") == "critic_fail":
        return True
    return r.get("origin") == "critic" and r.get("type") in PUBLIC_TYPES and bool(r.get("still_present"))


def same_issue(r: dict[str, Any], issues: list[Any]) -> bool:
    """기록 r과 같은 위치·유형의 이슈가 issues에 있는가(최종 검사에서 남았는가)."""
    key = repeat_key({"loc": r.get("sub_loc") or r["loc"], "type": r.get("type"), "comment": r.get("comment")})
    keys = {repeat_key(i) for i in issues}
    return key in keys or (key[0], key[1], "") in {(k[0], k[1], "") for k in keys}


def remap(records: list[dict[str, Any]], mapping: dict[int, int]) -> list[dict[str, Any]]:
    """절이 빠져 번호가 당겨지면 기록의 sections[i]도 새 번호로. 빠진 절을 가리키던 기록은 남기되 still_present=False."""
    out = []
    for r in records:
        r = dict(r)
        m = re.match(r"^sections\[(\d+)\]", r["loc"] or "")
        if m:
            new = mapping.get(int(m.group(1)))
            if new is None:
                r["still_present"] = False
            else:
                r["loc"] = f"sections[{new}]"
                if r.get("sub_loc"):
                    r["sub_loc"] = re.sub(r"^sections\[\d+\]", f"sections[{new}]", r["sub_loc"])
        out.append(r)
    return out


def _target_exists(page: TopicPage, sub: str) -> bool:
    """하위 위치가 최종판에 아직 있는가(지운 시각 요소·뺀 머리 타일이면 False)."""
    if sub in ("title", "summary"):
        return True
    if sub.startswith("head_tiles"):
        return False  # 검수자가 지적한 머리 타일은 최종판에서 뺀다(_drop_code_bad_sections)
    m = _SEC.match(sub) or _PARA.match(sub) or _HEAD.match(sub)
    if not m:
        return False
    i = int(m.group(1))
    if i >= len(page.sections):
        return False
    s = page.sections[i]
    if (pm := _PARA.match(sub)) is not None:
        return int(pm.group(2)) < len(s.paragraphs)
    part = m.group(2) if m.re is _SEC else None
    if part in ("bars", "table", "events", "tiles"):
        return s.visual == part
    if part in ("slide", "slide_caption"):
        return bool(s.slide)
    return True


def settle(records: list[dict[str, Any]], page: TopicPage) -> list[dict[str, Any]]:
    """가리키는 대상이 최종판에 없으면(지운 시각 요소 등) still_present=False(공개 배지 없음, 관리 기록은 남김)."""
    out = []
    for r in records:
        if r.get("still_present") and r.get("origin") in ("code", "critic") and not _target_exists(page, r.get("sub_loc") or r["loc"]):
            r = r | {"still_present": False}
        out.append(r)
    return out


def display_loc(r: dict[str, Any], page: TopicPage) -> str | None:
    """공개 표시 위치: 제목·요약·sections[i].heading·sections[i].paragraphs[j]. critic_fail은 None(토픽 머리 한 줄)."""
    if r.get("origin") == "critic_fail":
        return None
    sub = r.get("sub_loc") or r["loc"]
    if sub in ("title", "summary"):
        return sub
    if (m := _PARA.match(sub)) and int(m.group(1)) < len(page.sections) and int(m.group(2)) < len(page.sections[int(m.group(1))].paragraphs):
        return sub
    if (m := re.match(r"^sections\[(\d+)\]", sub)) and int(m.group(1)) < len(page.sections):
        return f"sections[{m.group(1)}].heading"
    return None


def public_marks(records: list[dict[str, Any]], page: TopicPage) -> tuple[list[str], bool]:
    """(공개 표시 위치 목록(문서 순서·중복 없음), 검수 실패 여부)."""
    pub = [r for r in records if is_public(r)]
    locs = list(dict.fromkeys(d for r in pub if (d := display_loc(r, page))))
    return locs, any(r.get("origin") == "critic_fail" for r in pub)
