"""수치 정규화(공통, S5 5.1-9): S4 영상 대조(video/align)와 S5 코드 검사(brief)가 같이 쓴다.

값으로 정규화해 비교한다(쉼표, K/M/B, %, x/배, 소수점, 한국어 큰 단위, 영어 수사 one~ninety·hundred·thousand·
million·billion). "1.2M"과 "one point two million"은 같은 값이다. 단위 환산(토큰당 ↔ 100만 토큰당)은 하지 않는다.
"""

from __future__ import annotations

import re

# 크기 단위. 한 글자는 대문자(K는 소문자도)만: 소문자 m·b·t는 미터·바이트·톤일 수 있다
MAGNITUDE = {"k": 1e3, "K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12, "bn": 1e9, "BN": 1e9, "mn": 1e6, "MN": 1e6,
             "thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12,
             "천": 1e3, "만": 1e4, "억": 1e8, "조": 1e12, "천만": 1e7, "백만": 1e6, "천억": 1e11}
# 숫자 + 선택 크기 단위. 한 글자 단위는 뒤에 글자가 이어지면 단위가 아님(5ms, 3Mbps). '2만큼'의 만은 크기가 아님
_NUM = re.compile(
    r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?"
    r"(?:\s*((?i:thousand|million|billion|trillion))\b|(bn|mn|BN|MN|[KMBT]|k)(?![A-Za-z])|\s*(천만|백만|천억|[천만억조])(?!큼))?")
SMALL = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split())}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
SCALES = {"thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12}
TOL = 1e-6
DECIMAL = re.compile(r"\d+(?:\.\d+)?")  # 이름·문장 속 수(쉼표·크기 단위 없이 숫자 그대로): 별칭의 버전 숫자, 선별 reason 대조


# 한국어 큰 단위가 이어진 수(1만1900, 3만5000, 1조500억, 2억8000만): 단위 뒤 숫자는 \w 뒤라 _NUM이 못 잡아 앞 조각만 값이 됐다
_KO_SEQ = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?:조|억|만)(?!큼)(?:\d+(?:\.\d+)?(?:조|억|만)(?!큼))*(?:\d{1,4}(?![\d.,]))?")
_KO_PART = re.compile(r"(\d+(?:\.\d+)?)(조|억|만)?")


def _ko_compounds(text: str) -> tuple[list[float], str]:
    """조각이 둘 이상인 한국어 큰 단위 수의 값과, 그 자리를 비운 글(나머지는 _NUM이 읽음)."""
    vals, out, last = [], [], 0
    for m in _KO_SEQ.finditer(text):
        parts = _KO_PART.findall(m.group())
        if len(parts) < 2:
            continue
        vals.append(sum(float(n) * MAGNITUDE.get(u, 1) for n, u in parts))
        out.append(text[last:m.start()] + " " * (m.end() - m.start()))
        last = m.end()
    return vals, "".join(out) + text[last:]


def _digits(text: str) -> list[tuple[float, bool]]:
    """(값, 크기 단위가 붙었는지)."""
    compound, text = _ko_compounds(text)
    out = [(v, True) for v in compound]
    for m in _NUM.finditer(text):
        whole, frac, word, letter, ko = m.groups()
        v = float(whole.replace(",", "") + (f".{frac}" if frac else ""))
        suffix = (word.lower() if word else None) or letter or ko
        out.append((v * MAGNITUDE.get(suffix, 1), bool(suffix)))
    return out


def _digits_values(text: str) -> list[float]:
    return [v for v, _s in _digits(text)]


def _word_cat(w: str) -> str | None:
    if w in SMALL:
        return "unit"
    if w in TENS:
        return "tens"
    if w == "hundred":
        return "hundred"
    if w in SCALES:
        return "scale"
    return "and" if w == "and" else None


def _follows(prev: str | None, cat: str, w: str) -> bool:
    """수사 묶음이 이어지는지. 'two three', 'twenty twenty', 'five and ten'은 따로 센다."""
    if prev is None:
        return True
    if prev == "unit":
        return cat in ("hundred", "scale")
    if prev == "tens":
        return (cat == "unit" and 1 <= SMALL[w] <= 9) or cat == "scale"
    if prev == "hundred":
        return cat in ("unit", "tens", "scale")
    return cat in ("unit", "tens")  # scale, and 다음


def _word_values(text: str) -> list[float]:
    """영어 수사 → 값. 'one point two million' = 1.2e6, 'twenty five' = 25, 'two hundred and fifty' = 250,
    'point three five' = 0.35. 'and'는 hundred·thousand 뒤에서만 잇는다."""
    toks = re.findall(r"[a-z]+", text.lower())
    out: list[float] = []
    total = current = 0.0
    prev: str | None = None

    def flush() -> None:
        nonlocal total, current, prev
        if prev is not None:
            out.append(total + current)
        total = current = 0.0
        prev = None

    i = 0
    while i < len(toks):
        w = toks[i]
        if w == "point" and i + 1 < len(toks) and SMALL.get(toks[i + 1], 10) < 10:
            value = total + current if prev is not None else 0.0
            i += 1
            digits = ""
            while i < len(toks) and SMALL.get(toks[i], 10) < 10:
                digits += str(SMALL[toks[i]])
                i += 1
            value += float(f"0.{digits}")
            if i < len(toks) and toks[i] in SCALES:
                value *= SCALES[toks[i]]
                i += 1
            out.append(value)
            total = current = 0.0
            prev = None
            continue
        cat = _word_cat(w)
        if cat is None or (cat == "and" and prev not in ("hundred", "scale")):
            flush()
            i += 1
            continue
        if cat == "and":
            prev = "and"
            i += 1
            continue
        if not _follows(prev, cat, w):
            flush()
        if cat == "unit":
            current += SMALL[w]
        elif cat == "tens":
            current += TENS[w]
        elif cat == "hundred":
            current = (current or 1) * 100
        else:
            total += (current or 1) * SCALES[w]
            current = 0.0
        prev = cat
        i += 1
    flush()
    return out


def number_values(text: str) -> list[float]:
    """글 안의 모든 수치 값(숫자 표기 + 영어 수사)."""
    return _digits_values(text) + _word_values(text)


# 글로 쓴 배수·분수·한국어 고유어 수사(작성 대조용, extra_values). 영상 대조(number_values)에는 넣지 않는다
_MULTIPLE = {"twice": 2, "double": 2, "doubled": 2, "doubles": 2, "doubling": 2, "triple": 3, "tripled": 3, "triples": 3,
             "tripling": 3, "quadruple": 4, "quadrupled": 4, "quadrupling": 4}
_FOLD = re.compile(r"\b(two|three|four|five|six|seven|eight|nine|ten)[\s-]?fold\b", re.I)
_DENOM = {"half": 2, "halves": 2, "third": 3, "quarter": 4, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
          "ninth": 9, "tenth": 10}
_FRACTION = re.compile(r"\b(a|one|two|three|four)[\s-](half|halves|thirds?|quarters?|fourths?|fifths?|sixths?|sevenths?|eighths?|ninths?|tenths?)\b", re.I)
_KO_TENS = {"열": 10, "스물": 20, "스무": 20, "서른": 30, "마흔": 40, "쉰": 50, "예순": 60, "일흔": 70, "여든": 80, "아흔": 90}
_KO_ONES = {"하나": 1, "한": 1, "둘": 2, "두": 2, "셋": 3, "세": 3, "넷": 4, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9}
_KO_NATIVE = re.compile(rf"({'|'.join(_KO_TENS)})\s?({'|'.join(sorted(_KO_ONES, key=len, reverse=True))})?\s?(?=건|개|명|번|가지|곳|살|군데|배)")


def extra_values(text: str) -> list[float]:
    """number_values가 못 읽는 글 수: 영어 배수(twice·doubled·tripling·threefold), 분수(one-fifth·a third·half),
    한국어 고유어 수사(서른 건·스물두 개). 작성 코드 검사가 근거 쪽 값에 더한다(2026-11-30, 표본 B19·B20·B34·B43·B79)."""
    low = text.lower()
    out = [float(v) for w, v in _MULTIPLE.items() for _ in re.finditer(rf"\b{w}\b", low)]
    out += [float(SMALL.get(m.group(1).lower(), TENS.get(m.group(1).lower(), 0))) for m in _FOLD.finditer(text)]
    for m in _FRACTION.finditer(text):
        num = 1 if m.group(1).lower() in ("a", "one") else SMALL[m.group(1).lower()]
        den = m.group(2).lower()
        out.append(num / _DENOM[den if den in _DENOM else den.removesuffix("s")])
    out += [0.5 for _ in re.finditer(r"\bhalf\b", low)]
    out += [float(_KO_TENS[m.group(1)] + _KO_ONES.get(m.group(2) or "", 0)) for m in _KO_NATIVE.finditer(text)]
    return out


def number_tokens(text: str) -> list[tuple[float, str]]:
    """숫자로 쓴 수와 그 원문 표기(반려 힌트용: 1.8e+09 같은 지수 표기 대신 근거 표기 '1.8B' 그대로)."""
    compound, rest = _ko_compounds(text)
    toks = [(v, m.group()) for v, m in zip(compound, (m for m in _KO_SEQ.finditer(text) if len(_KO_PART.findall(m.group())) > 1), strict=True)]
    for m in _NUM.finditer(rest):
        v = _digits(m.group())
        if v:
            toks.append((v[0][0], m.group().strip()))
    return toks


def reading_value(value: str, unit: str) -> float | None:
    """판독 값 하나 → 수. 값에 크기 단위가 없고 unit이 크기 단위(K, M, B, million, 만, 억 등)면 곱한다."""
    nums = _digits(value)
    if nums:
        v, has_suffix = nums[0]
    else:
        words = _word_values(value)
        if not words:
            return None
        v, has_suffix = words[0], False
    head = (unit or "").strip().split(" ")[0]
    head = head.lower() if head.lower() in SCALES else head
    if not has_suffix and head in MAGNITUDE:
        v *= MAGNITUDE[head]
    return v


def same(a: float, b: float) -> bool:
    return abs(a - b) <= TOL * max(1.0, abs(a), abs(b))
