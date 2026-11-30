"""표기 정규화 v0(S5_TASK 5.3). 원문은 바꾸지 않고 별칭 표(aliases)를 만들어 묶기 신호·작성자 입력·코드 자동 수정에 쓴다.

| 후보 | status |
| keywords.yaml 별칭 | approved(keyword_id 붙음. 주제어라 묶기의 '같은 대상' 신호로는 쓰지 않음) |
| 표기 차이만(대소문자·띄어쓰기·하이픈·점) | 자동 approved |
| 음차·약어 사전(brief.yaml aliases.transliteration)으로 바꾸면 같은 이름(GPT-6 루나 ↔ GPT-6 Luna) | 자동 approved, 정본은 원문 표기(영문) |
| 이름 속 숫자·버전·크기가 다름 | 후보로도 만들지 않음(rapidfuzz 점수와 무관) |
| 그 밖에 rapidfuzz 점수가 높은 쌍 | candidate. 묶기 신호로만, decide가 같다고 하면 approved |
| 영상 name_pairs | 그 영상 안에서만 교정(EvidencePack Member.corrections), 전역으로 올리지 않음 |
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache

from ..core import config
from ..core.config import KeywordsConfig
from ..core.config_brief import BriefConfig
from ..core.db import DB, now_kst
from ..core.numbers import DECIMAL
from .evidence import Member

# 크기·등급 낱말: 이름에 붙으면 다른 제품(GPT-5 ↔ GPT-5 mini)
SIZE_WORDS = {"mini", "nano", "micro", "small", "medium", "large", "xl", "pro", "max", "plus", "lite", "flash",
              "ultra", "turbo", "air", "base", "instruct", "preview"}


def norm_key(name: str) -> str:
    """표기 차이(대소문자, 공백, 하이픈, 점, 밑줄)를 지운 열쇠. 숫자 사이의 점은 남긴다(3.5 ≠ 35)."""
    s = name.lower().strip()
    s = re.sub(r"(?<=\d)\.(?=\d)", "․", s)  # 소수점 보호
    s = re.sub(r"[\s\-._·]+", "", s)
    return s.replace("․", ".")


_SEP = re.compile(r"([\s\-_/]+)")
# 한글 경계: 앞은 글자가 아니고, 뒤는 글자가 아니거나 조사(솔루션의 '솔'은 잡지 않음). A1-4/A3-4: 겹조사·서술격
# 조사까지 잡게 조사를 1회 이상 이어 붙이고(으로는·에서의 등은 기존 조사 합성으로 커버), 목록도 넓힘
# 식별자 보호(v1.3·A1-13/A3-8: 명세 5.14-4 그대로): 앞이 @ / _ . - + 영숫자, 뒤가 / _ - + 영숫자인 자리는 안 바꿈
_BEFORE = r"(?<![0-9A-Za-z가-힣@/_.\-])"
_GUARD = r"(?![\-/_0-9A-Za-z])"
_PARTICLE = (r"(?:으로|에서|보다|처럼|까지|부터|에게|이라는|라는|이며|이고|이나|하고|재단|랑|은|는|이|가|을|를|"
            r"의|에|와|과|도|로|만|나|다|급|용|형|당)")
_AFTER = rf"(?=$|[^0-9A-Za-z가-힣]|{_PARTICLE}+(?:$|[^가-힣]))"
# 한글 표기 낱말(사전 값) 경계(용어 표기 (d)): 앞 '-'(GPT-라이브), 뒤 숫자·'-'(큐원3.8-27B·젬마4-31B)는 허용. 식별자 문자·영문은 그대로 막음
_KO_BEFORE = r"(?<![0-9A-Za-z가-힣@/_.])"
_KO_GUARD = r"(?![/_A-Za-z])"
_KO_AFTER = rf"(?=$|[^A-Za-z가-힣]|{_PARTICLE}+(?:$|[^가-힣]))"
_SHORT_STRICT = {"Large", "Llama", "Luna", "Kimi"}  # 2글자 중 조사가 붙으면 일반 낱말과 겹치는 것(라지만·라마도)은 조사 없이 나올 때만
_HANGUL = re.compile(r"[가-힣]")
# 인용문("…"·“…”·「…」)·코드(`…`)·URL 안은 치환하지 않는다(표기 기준 5·6)
_PROTECTED = re.compile(r'"[^"\n]*"|“[^”]*”|「[^」]*」|`[^`]*`|https?://\S+')


def _alts(translit: dict[str, str]) -> dict[str, list[str]]:
    """낱말(소문자) → 같은 이름의 다른 표기들. 사전 값은 '소넷|소네트'처럼 여러 음차를 '|'로."""
    out: dict[str, list[str]] = {}
    for en, ko in translit.items():
        forms = [en, *ko.split("|")]
        for f in forms:
            out.setdefault(f.lower(), [])
            out[f.lower()] += [x for x in forms if x.lower() != f.lower() and x not in out[f.lower()]]
    return out


def to_original(name: str, translit: dict[str, str]) -> str:
    """한글 음차 낱말(사전, '클로드 코드' 같은 여러 낱말 표기 포함)을 영문으로 되돌린 표기. 사전에 없는 낱말은 그대로."""
    for pat, en in word_patterns(translit):
        name = pat.sub(en, name)
    return name


def english_target(name: str, translit: dict[str, str]) -> str | None:
    """이름 전체를 영문으로 바꿀 수 있으면 그 표기, 한글이 남으면 None('Claude 코드' 같은 반쪽 표기를 정본으로 만들지 않음)."""
    out = to_original(name, translit)
    return None if _HANGUL.search(out) else out


def apply_translit(text: str, pats: list[tuple[re.Pattern[str], str]]) -> str:
    """인용문·코드·URL 밖에만 음차 → 영문 치환."""
    out, last = [], 0
    for m in [*_PROTECTED.finditer(text), None]:
        part = text[last:m.start() if m else len(text)]
        for pat, en in pats:
            part = pat.sub(en, part)
        out.append(part + (m.group() if m else ""))
        last = m.end() if m else last
    return "".join(out)


def strip_protected(text: str) -> str:
    """인용문·코드·URL을 공백으로 지운 글(탐지용)."""
    return _PROTECTED.sub(" ", text)


def dict_pairs(text: str, translit: dict[str, str]) -> dict[str, list[str]]:
    """글에 나온 사전 낱말: 영문 → 나온 한글 표기들(작성자 입력 aliases의 '한글 → 영문' 쌍)."""
    out: dict[str, list[str]] = {}
    for pat, en in word_patterns(translit):
        for m in pat.finditer(text):
            if m.group() not in out.setdefault(en, []):
                out[en].append(m.group())
    return {k: v for k, v in out.items() if v}


def translit_pattern(name: str, translit: dict[str, str]) -> re.Pattern[str] | None:
    """이름의 음차 섞인 표기를 모두 잡는 정규식(낱말 사이 띄어쓰기·하이픈은 있어도 없어도). 사전 낱말이 없으면 None.
    예: 'DeepSeek V4.1 Flash' → '딥시크-V4.1 플래시', 'DeepSeek-V4.1 플래시'도(반영 확인 리뷰 F10)."""
    alts = _alts(translit)
    toks = [t for t in _SEP.split(name) if t and not _SEP.fullmatch(t)]
    if not any(t.lower() in alts for t in toks):
        return None
    parts = ["(?:" + "|".join(re.escape(x) for x in sorted({t, *alts.get(t.lower(), [])}, key=len, reverse=True)) + ")"
             for t in toks]
    return re.compile(_BEFORE + r"[\s\-]?".join(parts) + _GUARD + _AFTER, re.IGNORECASE)


_AMBIGUOUS_COMMON = {"Flash": "메모리", "Solar": "패널", "Argon": "가스", "Large": "사이즈",  # A1-8/A2-8:
                     "Carbon": "배출|크레딧|중립|파이버|나노", "Rust": "벨트"}
# 일반 외래어 뒤에 오는 낱말(플래시 메모리·솔라 패널·아르곤 가스·라지 사이즈·카본 배출·러스트 벨트)이면 이름이 아니라 일반어로 보고 안 바꿈.
# 모델명 뒤(제미나이 4 아르곤)처럼 이 낱말이 안 이어지면 그대로 바뀐다


def word_patterns(translit: dict[str, str]) -> list[tuple[re.Pattern[str], str]]:
    """사전 낱말 하나하나의 음차 → 영문(S6-1 v1.3). 토픽 이름에 안 걸린 단독 낱말("제미나이는", "앤트로픽의")도 원문 표기로.
    긴 표기부터(사전 전체에서: '클로드 코드'가 '클로드'보다 먼저). 1글자("솔")는 이름 패턴에서만"""
    return list(_word_patterns(tuple(translit.items())))


@lru_cache(maxsize=8)
def _word_patterns(items: tuple[tuple[str, str], ...]) -> tuple[tuple[re.Pattern[str], str], ...]:
    pairs = [(k, en) for en, ko in items for k in ko.split("|") if len(k) >= 2]
    out = []
    for k, en in sorted(pairs, key=lambda p: len(p[0]), reverse=True):
        guard = rf"(?!\s*(?:{_AMBIGUOUS_COMMON[en]}))" if en in _AMBIGUOUS_COMMON else ""
        after = _KO_AFTER if len(k) >= 3 or en not in _SHORT_STRICT else r"(?=$|[^A-Za-z가-힣])"
        out.append((re.compile(_KO_BEFORE + re.escape(k) + _KO_GUARD + guard + after), en))
    return tuple(out)


def numbers_of(name: str) -> tuple[str, ...]:
    return tuple(DECIMAL.findall(name))


def sizes_of(name: str) -> frozenset[str]:
    return frozenset(w for w in re.findall(r"[a-z]+", name.lower()) if w in SIZE_WORDS)


def differs_in_version(a: str, b: str) -> bool:
    """이름 속 숫자·버전·크기가 다르면 같은 대상 후보로도 만들지 않는다(S5 결정)."""
    return numbers_of(a) != numbers_of(b) or sizes_of(a) != sizes_of(b)


@dataclass
class AliasRow:
    canonical: str
    alias: str
    status: str  # candidate / approved / rejected
    reason: str
    keyword_id: str | None = None
    evidence: list[str] = field(default_factory=list)  # 이 표기가 나온 구성원 키
    origin: str = "normalizer"


@dataclass
class AliasTable:
    rows: list[AliasRow]

    def approved(self) -> dict[str, str]:
        """표기 → 정본(같은 대상 별칭만, 키워드 별칭 제외)."""
        return {r.alias: r.canonical for r in self.rows if r.status == "approved" and r.keyword_id is None}

    def canonical(self, name: str) -> str:
        return self.approved().get(name, name)

    def entity_keys(self, names: list[str]) -> set[str]:
        """묶기 신호용 이름 열쇠: 승인 별칭은 정본으로, 후보 별칭은 두 쪽 모두."""
        amap = self.approved()
        out = {norm_key(amap.get(n, n)) for n in names if n.strip()}
        for r in self.rows:
            if r.status == "candidate" and r.keyword_id is None and (norm_key(r.alias) in out or norm_key(r.canonical) in out):
                out |= {norm_key(r.alias), norm_key(r.canonical)}
        return out

    def counts(self) -> dict[str, int]:
        ent = [r for r in self.rows if r.keyword_id is None]
        return {"candidates": sum(r.status == "candidate" for r in ent),
                "auto_approved": sum(r.status == "approved" and r.reason.startswith("표기 차이") for r in ent),
                "rejected": sum(r.status == "rejected" for r in ent)}


def build(members: list[Member], keywords: KeywordsConfig, fuzz_min: float,
          translit: dict[str, str] | None = None) -> AliasTable:
    """구성원의 이름(글 카드 entities, 영상 판독 표기, 레포 이름)에서 별칭 후보를 만든다(LLM 없음)."""
    from rapidfuzz import fuzz

    rows: list[AliasRow] = []
    for k in keywords.keywords:
        for a in k.aliases:
            if a != k.canonical:
                rows.append(AliasRow(k.canonical, a, "approved", "keywords.yaml 별칭", keyword_id=k.id))
    seen: dict[str, Counter[str]] = {}
    where: dict[str, set[str]] = {}
    for m in members:
        for name in dict.fromkeys(n.strip() for n in m.entities if n and n.strip()):
            key = norm_key(name)
            if not key:
                continue
            seen.setdefault(key, Counter())[name] += 1
            where.setdefault(name, set()).add(m.key)
    canon: dict[str, str] = {}
    for key, forms in seen.items():
        # 정본: 가장 많이 나온 표기. 같으면 대문자가 많은 쪽(Claude Code > claude code), 그다음 사전순
        best = sorted(forms, key=lambda f: (-forms[f], -sum(c.isupper() for c in f), f))[0]
        canon[key] = best
        for f in forms:
            if f != best and numbers_of(f) == numbers_of(best):  # 'Llama 3 8B' ↔ 'Llama 38B'는 표기 차이가 아님
                rows.append(AliasRow(best, f, "approved", "표기 차이만(대소문자·띄어쓰기·하이픈·점)",
                                     evidence=sorted(where[f])))
    # 음차·약어 사전: 한글 음차 낱말을 영문으로 되돌려 같은 열쇠가 되면 같은 이름(PR #9 리뷰 R11, 음차 후보 원천이 없어 0건)
    if translit:
        groups: dict[str, list[str]] = {}
        for best in canon.values():
            groups.setdefault(norm_key(to_original(best, translit)), []).append(best)
        for forms in groups.values():
            # 정본: 원문 표기(한글이 적은 쪽), 같으면 많이 나온 쪽. 한글이 남은 정본도 사전으로 전부 영문화되면 영문이 정본(용어 표기 (d))
            forms.sort(key=lambda f: (sum("가" <= c <= "힣" for c in f), -sum(seen[norm_key(f)].values()), f))
            en = english_target(forms[0], translit) if _HANGUL.search(forms[0]) else None
            for f in forms[1:] if en is None else forms:
                if numbers_of(f) == numbers_of(en or forms[0]):
                    reason = "음차·약어 사전(brief.yaml aliases.transliteration)" if f is not forms[0] or en is None else "사전 영문화(한글 표기만 나온 이름)"
                    rows.append(AliasRow(en or forms[0], f, "approved", reason, evidence=sorted(where.get(f, set()))))
    keys = sorted(canon)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            ca, cb = canon[a], canon[b]
            if differs_in_version(ca, cb) or min(len(a), len(b)) < 4:
                continue
            score = fuzz.ratio(a, b)
            if score >= fuzz_min:
                first, second = sorted((ca, cb), key=lambda f: (-sum(seen[norm_key(f)].values()), f))
                rows.append(AliasRow(first, second, "candidate", f"rapidfuzz {score:.0f}",
                                     evidence=sorted(where.get(ca, set()) | where.get(cb, set()))))
    return AliasTable(rows)


def save(db: DB, table: AliasTable, run_id: str) -> None:
    """(canonical, alias)마다 한 행. 이미 있으면 seen을 늘리고 상태는 더 확정된 쪽으로(candidate → approved/rejected)."""
    now = now_kst()
    with db.conn:
        for r in table.rows:
            old = db.conn.execute("SELECT id, status FROM aliases WHERE canonical=? AND alias=?",
                                  (r.canonical, r.alias)).fetchone()
            if old is None:
                db.conn.execute(
                    "INSERT INTO aliases(canonical, alias, keyword_id, reason, evidence_json, origin, status, seen, run_id,"
                    " updated_at) VALUES (?,?,?,?,?,?,?,1,?,?)",
                    (r.canonical, r.alias, r.keyword_id, r.reason, json.dumps(r.evidence, ensure_ascii=False), r.origin,
                     r.status, run_id, now))
            else:
                status = old["status"] if old["status"] != "candidate" else r.status
                db.conn.execute("UPDATE aliases SET seen=seen+1, status=?, run_id=?, updated_at=?, evidence_json=? "
                                "WHERE id=?", (status, run_id, now, json.dumps(r.evidence, ensure_ascii=False), old["id"]))


def decided_table(db: DB, members: list[Member], cfg: BriefConfig) -> AliasTable:
    """이번 주 구성원의 별칭 표(keywords.yaml 별칭 + 설정의 임계값·음차 사전)에 지난 판정을 반영."""
    return load_decided(db, build(members, config.load("keywords.yaml"), cfg.aliases.fuzz_min_score, cfg.aliases.transliteration))


def load_decided(db: DB, table: AliasTable) -> AliasTable:
    """지난 실행에서 decide·편집장이 확정한 상태(approved/rejected)를 이번 표에 반영."""
    done = {(r["canonical"], r["alias"]): r["status"] for r in db.conn.execute(
        "SELECT canonical, alias, status FROM aliases WHERE status!='candidate'")}
    for r in table.rows:
        if r.status == "candidate" and (r.canonical, r.alias) in done:
            r.status = done[(r.canonical, r.alias)]
    return table

