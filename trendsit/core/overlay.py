"""사용자 설정 덮어쓰기(관리 화면 /admin/, ADMIN_설계 2장 + 11/30 키워드 모델 변경).

저장소 기본값(config/*.yaml)은 그대로 두고, 바꾼 것만 관리 폴더(기본 data/admin, 환경 변수 TRENDSIT_ADMIN_DIR)에 둔다.
config.load()가 기본 YAML을 읽은 뒤 검증 직전에 여기 merge()로 얹는다. 파일이 없으면 기본값 그대로(같은 dict).

파일
- keywords.yaml  사람이 쓰는 칸만(관리 서버가 쓴다): 이름(name), 한 줄 설명(note), 켜짐(enabled),
                  뺀 별칭(removed_aliases), 다시 만들기 요청 시각(regenerate_requested_at), 제외어 add/remove
- keywords_managed.yaml  시스템이 쓰는 칸(자동 확장기가 쓴다, 관리 서버는 읽기만): 정의 문장·별칭·만든 시각·만든 이름
- sources.yaml   켜짐, 우선순위, 유형별 설정(options), 추가 소스(added_text, added_video), 추적 레포 add/remove

키워드 한 개의 실제 값(effective_keywords)
- 이름: 사용자 name, 없으면 기본 canonical
- 관리 칸 출처(source): auto(managed 파일이 지금 이름으로 만든 것) > default(기본 키워드이고 이름이 그대로) > pending
- pending이면 별칭 = 이름 하나, 정의 문장 = 이름으로 만든 임시 문장(NAME_ONLY_DEFINITION). 확장 전에도 파이프라인이 돈다
- 사용자가 뺀 별칭은 마지막에 뺀다(대소문자 무시). 별칭이 0개가 되어도 된다(키워드 매칭은 안 되고 임베딩 판정만)

평가 재현성: config_dir을 직접 넘기는 호출(테스트·eval)과 환경 변수 TRENDSIT_ADMIN_OVERLAY=0이면 얹지 않는다.
검증 실패: 그 파일만 기본값으로 돌아가고 경고(stderr + WARNINGS). nightly는 status()로 해시·오류를 실행 기록에 남긴다.
"""

from __future__ import annotations

import copy
import hashlib
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

USER_FILES = ("keywords.yaml", "sources.yaml", "brief.yaml", "notify.yaml")  # 관리 서버가 쓰는 파일(적용 대기 해시 대상)
MANAGED_FILE = "keywords_managed.yaml"  # 자동 확장기가 쓰는 파일(해시 대상 아님: nightly 안에서 바뀐다)
OVERLAID = ("keywords.yaml", "filter.yaml", "sources.yaml", "brief.yaml", "ops.yaml")  # config.load가 덮어쓰기를 얹는 설정
PRIORITIES = ("high", "normal", "low")

WARNINGS: list[str] = []  # 이 프로세스에서 덮어쓰기를 버리고 기본값으로 돈 이유(중복 없이)


def admin_dir() -> Path:
    from .config import ROOT

    return Path(os.environ.get("TRENDSIT_ADMIN_DIR") or ROOT / "data" / "admin")


def enabled() -> bool:
    return os.environ.get("TRENDSIT_ADMIN_OVERLAY", "1") not in ("0", "false", "off")


def name_only_definition(name: str, note: str | None = None) -> str:
    """정의 문장이 아직 없는 키워드(pending)의 임베딩 쿼리. 확장기가 채우기 전까지만 쓴다."""
    text = f"{name}에 관한 소식과 기술 글"
    return f"{text}. {note}" if note else text


# ---------- 파일 형식 ----------
class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UserKeyword(_Strict):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    note: str | None = Field(default=None, max_length=200)
    enabled: bool = True
    removed_aliases: list[str] = Field(default_factory=list, max_length=50)
    regenerate_requested_at: str | None = None


class ExcludeEdit(_Strict):
    add: list[str] = Field(default_factory=list, max_length=100)
    remove: list[str] = Field(default_factory=list, max_length=100)


class UserKeywords(_Strict):
    version: Literal[1] = 1
    keywords: dict[str, UserKeyword] = Field(default_factory=dict)
    exclude: ExcludeEdit = ExcludeEdit()


class ManagedKeyword(_Strict):
    for_name: str = Field(min_length=1)  # 이 이름으로 만들었다(이름이 바뀌면 pending으로 돌아감)
    definition: str = Field(min_length=10, max_length=300)
    aliases: list[str] = Field(default_factory=list, max_length=50)
    generated_at: str
    generator: str | None = None  # 확장기 이름·모델(기록용)


class ManagedKeywords(_Strict):
    version: Literal[1] = 1
    keywords: dict[str, ManagedKeyword] = Field(default_factory=dict)


class TrackedEdit(_Strict):
    add: list[str] = Field(default_factory=list)
    remove: list[str] = Field(default_factory=list)


class UserSources(_Strict):
    version: Literal[1] = 1
    enabled: dict[str, bool] = Field(default_factory=dict)
    priority: dict[str, Literal["high", "normal", "low"]] = Field(default_factory=dict)
    options: dict[str, dict[str, Any]] = Field(default_factory=dict)  # 소스 항목에 칸 단위로 얹는다(검증은 SourcesConfig)
    added_text: list[dict[str, Any]] = Field(default_factory=list)
    added_video: list[dict[str, Any]] = Field(default_factory=list)
    tracked: TrackedEdit = TrackedEdit()


OPTION_KEYS = ("request_interval_s", "arxiv", "hackernews")  # options에 둘 수 있는 칸(유형별 설정)


# ---------- 읽기 ----------
class OverlayError(Exception):
    pass


_PARSED: dict[str, tuple[str, Any]] = {}  # 경로 → (읽은 글, 파싱 결과). 파싱이 비싸서 같은 글이면 다시 파싱하지 않음


def load_yaml(path: Path) -> Any:
    """yaml.safe_load(path 글). 파일은 매번 읽고 글이 지난번과 같을 때만 파싱 결과를 깊은 복사로 돌려준다
    (무효화 = 내용 비교라 저장 직후에도 낡은 값이 나오지 않음). FileNotFoundError·YAMLError는 그대로."""
    text = path.read_text(encoding="utf-8")
    key = str(path)
    hit = _PARSED.get(key)
    if hit is None or hit[0] != text:
        hit = (text, yaml.safe_load(text))
        _PARSED[key] = hit
    return copy.deepcopy(hit[1])


def _read(path: Path) -> Any:
    try:
        return load_yaml(path)
    except FileNotFoundError:
        return None
    except yaml.YAMLError as e:
        raise OverlayError(f"{path.name}: YAML 형식 오류") from e


def _parse(model: type[BaseModel], path: Path) -> Any:
    data = _read(path)
    if data is None:
        return None
    try:
        return model.model_validate(data)
    except ValidationError as e:
        first = e.errors()[0]
        loc = ".".join(str(p) for p in first["loc"])
        raise OverlayError(f"{path.name}: {loc or '(최상위)'}: {first['msg']}") from e


def read_user_keywords(d: Path) -> UserKeywords | None:
    return _parse(UserKeywords, d / "keywords.yaml")


def read_managed(d: Path) -> ManagedKeywords | None:
    return _parse(ManagedKeywords, d / MANAGED_FILE)


def read_user_sources(d: Path) -> UserSources | None:
    return _parse(UserSources, d / "sources.yaml")


def read_user_brief(d: Path) -> Any:
    from .overlay_more import UserBrief

    return _parse(UserBrief, d / "brief.yaml")


def read_user_notify(d: Path) -> Any:
    from .overlay_more import UserNotify

    return _parse(UserNotify, d / "notify.yaml")


# ---------- 키워드 ----------
@dataclass
class EffKeyword:
    id: str
    name: str
    note: str | None
    enabled: bool
    origin: Literal["default", "added"]
    source: Literal["default", "auto", "pending"]
    definition: str | None  # pending이면 None(파이프라인은 name_only_definition을 쓴다)
    aliases: list[str]  # 뺀 별칭을 제외한 실제 별칭
    all_aliases: list[str]  # 빼기 전
    removed_aliases: list[str]
    generated_at: str | None
    regenerate_requested_at: str | None
    regenerate_pending: bool
    base_note: str | None = None
    changed: bool = False  # 기본값과 다른가(사용자 항목이 있는가)

    def dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class _BaseKw:
    id: str
    canonical: str
    aliases: list[str]
    note: str | None
    definition: str | None


def _base_keywords(kw_raw: dict[str, Any], flt_raw: dict[str, Any] | None) -> list[_BaseKw]:
    defs = {i.get("keyword_id"): i.get("text") for i in (flt_raw or {}).get("interests") or [] if isinstance(i, dict)}
    out = []
    for k in kw_raw.get("keywords") or []:
        out.append(_BaseKw(k["id"], k["canonical"], list(k.get("aliases") or []), k.get("note"), defs.get(k["id"])))
    return out


def effective_keywords(kw_raw: dict[str, Any], flt_raw: dict[str, Any] | None, user: UserKeywords | None,
                       managed: ManagedKeywords | None) -> list[EffKeyword]:
    """기본 키워드(순서 유지) + 추가 키워드(사용자 파일 순서). 꺼진 것도 포함(enabled=False)."""
    user = user or UserKeywords()
    managed = managed or ManagedKeywords()
    base = _base_keywords(kw_raw, flt_raw)
    base_ids = {b.id for b in base}
    rows: list[tuple[str, _BaseKw | None]] = [(b.id, b) for b in base]
    rows += [(kid, None) for kid in user.keywords if kid not in base_ids]
    out = []
    for kid, b in rows:
        u = user.keywords.get(kid)
        name = (u.name if u and u.name else None) or (b.canonical if b else kid)
        m = managed.keywords.get(kid)
        if m and m.for_name == name:
            source, definition, aliases, gen = "auto", m.definition, list(m.aliases), m.generated_at
        elif b and name == b.canonical:
            source, definition, aliases, gen = "default", b.definition, list(b.aliases), None
        else:
            source, definition, aliases, gen = "pending", None, [name], None
        removed = list(u.removed_aliases) if u else []
        gone = {a.casefold() for a in removed}
        req = u.regenerate_requested_at if u else None
        out.append(EffKeyword(
            id=kid, name=name, note=(u.note if u and u.note else None), enabled=u.enabled if u else True,
            origin="default" if b else "added", source=source, definition=definition,  # type: ignore[arg-type]
            aliases=[a for a in aliases if a.casefold() not in gone], all_aliases=aliases, removed_aliases=removed,
            generated_at=gen, regenerate_requested_at=req,
            regenerate_pending=bool(req) and (source != "auto" or (gen or "") < (req or "")),
            base_note=b.note if b else None, changed=u is not None))
    return out


def _merge_keywords(kw_raw: dict[str, Any], effs: list[EffKeyword], user: UserKeywords | None) -> dict[str, Any]:
    data = copy.deepcopy(kw_raw)
    data["keywords"] = [{"id": e.id, "canonical": e.name, "aliases": e.aliases,
                         **({"note": e.note or e.base_note} if (e.note or e.base_note) else {})}
                        for e in effs if e.enabled]
    if user:
        gone = {w.casefold() for w in user.exclude.remove}
        exclude = [w for w in data.get("exclude") or [] if w.casefold() not in gone]
        have = {w.casefold() for w in exclude}
        exclude += [w for w in user.exclude.add if w.casefold() not in have and w.casefold() not in gone]
        data["exclude"] = exclude
    return data


def _merge_filter(flt_raw: dict[str, Any], effs: list[EffKeyword]) -> dict[str, Any]:
    data = copy.deepcopy(flt_raw)
    base = {i["keyword_id"]: i for i in flt_raw.get("interests") or []}
    on = {e.id: e for e in effs if e.enabled}
    interests = []
    for kid, item in base.items():  # 기본 순서 유지
        e = on.get(kid)
        if e is None:
            continue
        interests.append({**item, "text": e.definition or name_only_definition(e.name, e.note)})
    interests += [{"keyword_id": e.id, "text": e.definition or name_only_definition(e.name, e.note)}
                  for e in on.values() if e.id not in base and (e.origin == "added" or e.source != "default")]
    data["interests"] = interests
    _merge_relevance_v2(data, effs)
    return data


def _merge_relevance_v2(data: dict[str, Any], effs: list[EffKeyword]) -> None:
    """관련성 판정 정의(relevance_v2.interests)·보강 별칭(extra_aliases)을 관리 화면 키워드에 잇는다(12/1).

    - 끈 키워드: 판정 정의와 보강 별칭에서 뺀다
    - 이름이 바뀌었거나 추가된 키워드(관리 칸 출처가 default가 아님): 판정 정의 = 시스템 정의(없으면 이름으로 만든 임시 문장),
      해당 안 함(not)은 비운다(옛 이름 기준이라). 보강 별칭도 옛 이름 기준이라 뺀다
    - 사용자가 뺀 별칭은 보강 별칭에서도 뺀다(보강이 다시 넣지 않게)
    기본 키워드를 그대로 두면 아무것도 바꾸지 않는다(덮어쓰기가 없으면 결과가 지금과 같다)."""
    v2 = data.get("relevance_v2")
    if not isinstance(v2, dict):
        return
    by = {e.id: e for e in effs}
    crit = dict(v2.get("interests") or {})
    extra = {k: list(v) for k, v in (v2.get("extra_aliases") or {}).items()}
    for e in effs:
        if not e.enabled:
            crit.pop(e.id, None)
            extra.pop(e.id, None)
            continue
        if e.source != "default" or e.origin == "added":
            if crit or e.id in crit:  # 판정 정의를 쓰는 설정일 때만(비어 있으면 운영이 interests 문구를 쓴다)
                crit[e.id] = {"text": e.definition or name_only_definition(e.name, e.note), "not": ""}
            extra.pop(e.id, None)
        gone = {a.casefold() for a in e.removed_aliases}
        if gone and e.id in extra:
            extra[e.id] = [a for a in extra[e.id] if a.casefold() not in gone]
    for kid in list(extra):
        if kid not in by:
            extra.pop(kid)
    v2["interests"], v2["extra_aliases"] = crit, extra


# ---------- 소스 ----------
def _merge_sources(src_raw: dict[str, Any], user: UserSources) -> dict[str, Any]:
    data = copy.deepcopy(src_raw)
    text = list(data.get("text") or []) + [copy.deepcopy(x) for x in user.added_text]
    video = list(data.get("video") or []) + [copy.deepcopy(x) for x in user.added_video]
    for entry in text + video:
        sid = entry.get("id")
        if sid in user.enabled:
            entry["enabled"] = user.enabled[sid]
        if sid in user.priority:
            entry["priority"] = user.priority[sid]
        for key, value in (user.options.get(sid) or {}).items():
            if key not in OPTION_KEYS:
                raise OverlayError(f"sources.yaml: options.{sid}.{key}: 바꿀 수 없는 칸")
            if isinstance(value, dict) and isinstance(entry.get(key), dict):
                entry[key] = {**entry[key], **value}
            else:
                entry[key] = value
    ids = {e.get("id") for e in text + video}
    unknown = sorted((set(user.enabled) | set(user.priority) | set(user.options)) - ids
                     - {"github_trending", "github_releases"})
    if unknown:
        raise OverlayError(f"sources.yaml: 없는 소스 {', '.join(unknown)}")
    data["text"], data["video"] = text, video
    gh = data.get("github") or {}
    tracked = [t for t in gh.get("tracked") or [] if t.get("repo") not in set(user.tracked.remove)]
    have = {t.get("repo") for t in tracked}
    tracked += [{"repo": r} for r in user.tracked.add if r not in have and r not in set(user.tracked.remove)]
    gh["tracked"] = tracked
    data["github"] = gh
    return data


# ---------- 관리 서버: 저장 전에 메모리의 덮어쓰기로 결과를 만들어 검증 ----------
def build_keywords(config_dir: Path, user: UserKeywords | None, managed: ManagedKeywords | None) -> tuple[Any, Any, list[EffKeyword]]:
    """(KeywordsConfig, FilterConfig, 키워드별 실제 값). 검증 실패는 ValidationError 그대로."""
    from . import config

    kw_raw, flt_raw = _base_raw(config_dir, "keywords.yaml"), _base_raw(config_dir, "filter.yaml")
    effs = effective_keywords(kw_raw, flt_raw, user, managed)
    kw = config.KeywordsConfig.model_validate(_merge_keywords(kw_raw, effs, user))
    flt = config.FilterConfig.model_validate(_merge_filter(flt_raw, effs))
    return kw, flt, effs


def build_sources(config_dir: Path, user: UserSources | None) -> Any:
    from . import config

    raw = _base_raw(config_dir, "sources.yaml")
    return config.SourcesConfig.model_validate(_merge_sources(raw, user) if user else raw)


def base_source_ids(config_dir: Path) -> set[str]:
    raw = _base_raw(config_dir, "sources.yaml")
    return {x["id"] for x in [*(raw.get("text") or []), *(raw.get("video") or [])]}


def base_tracked(config_dir: Path) -> list[str]:
    raw = _base_raw(config_dir, "sources.yaml")
    return [t["repo"] for t in (raw.get("github") or {}).get("tracked") or []]


# ---------- config.load에서 부르는 곳 ----------
def _warn(msg: str) -> None:
    if msg not in WARNINGS:
        WARNINGS.append(msg)
        print(f"[관리 설정 경고] {msg} — 기본값으로 진행", file=sys.stderr)


def _base_raw(config_dir: Path, name: str) -> dict[str, Any]:
    return load_yaml(config_dir / name) or {}


def merge(name: str, data: Any, config_dir: Path, d: Path | None = None) -> Any:
    """기본 YAML data에 덮어쓰기를 얹은 dict. 덮어쓰기 파일이 없으면 data를 그대로 돌려준다. 오류는 OverlayError."""
    d = d or admin_dir()
    if name in ("keywords.yaml", "filter.yaml"):
        user, managed = read_user_keywords(d), read_managed(d)
        if user is None and managed is None:
            return data
        kw_raw = data if name == "keywords.yaml" else _base_raw(config_dir, "keywords.yaml")
        flt_raw = data if name == "filter.yaml" else _base_raw(config_dir, "filter.yaml")
        effs = effective_keywords(kw_raw, flt_raw, user, managed)
        return _merge_keywords(data, effs, user) if name == "keywords.yaml" else _merge_filter(data, effs)
    if name == "sources.yaml":
        user_s = read_user_sources(d)
        return data if user_s is None else _merge_sources(data, user_s)
    if name in ("brief.yaml", "ops.yaml"):
        from . import overlay_more as om

        if name == "brief.yaml":
            ub = read_user_brief(d)
            return data if ub is None else om.merge_brief(data, ub)
        un = read_user_notify(d)
        return data if un is None else om.merge_ops(data, un)
    return data


def apply(name: str, data: Any, config_dir: Path, validate: Any) -> Any:
    """merge → validate. 덮어쓰기가 틀리면 경고 후 기본값으로 validate."""
    try:
        merged = merge(name, data, config_dir)
        if merged is data:
            return validate(data)
        return validate(merged)
    except (OverlayError, ValidationError, KeyError, TypeError, AttributeError) as e:
        _warn(f"{name} 덮어쓰기 무시: {_short(e)}")
        return validate(data)


def _short(e: Exception) -> str:
    if isinstance(e, ValidationError):
        first = e.errors()[0]
        return f"{'.'.join(str(p) for p in first['loc'])}: {first['msg']}"
    return str(e)[:300]


# ---------- 적용 대기·nightly 기록 ----------
def file_hash(d: Path | None = None) -> str | None:
    """사람이 쓰는 덮어쓰기 파일들의 해시(없으면 None). 관리 화면의 적용 대기 판정과 nightly 기록에 쓴다."""
    d = d or admin_dir()
    h = hashlib.sha256()
    seen = False
    for name in USER_FILES:
        p = d / name
        if p.exists():
            seen = True
            h.update(name.encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()[:16] if seen else None


def status(d: Path | None = None, config_dir: Path | None = None) -> dict[str, Any]:
    """{hash, files, errors}. nightly 시작 때 runs.summary_json.config_overlay에 남긴다."""
    from . import config

    d = d or admin_dir()
    config_dir = config_dir or config.ROOT / "config"
    errors = []
    for name in OVERLAID:
        try:
            data = _base_raw(config_dir, name)
            merged = merge(name, data, config_dir, d)
            if merged is not data:
                config.FILES[name].model_validate(merged)
        except (OverlayError, ValidationError, KeyError, TypeError, AttributeError) as e:
            errors.append(f"{name}: {_short(e)}")
    files = [n for n in (*USER_FILES, MANAGED_FILE) if (d / n).exists()]
    return {"hash": file_hash(d), "files": files, "errors": errors, "enabled": enabled()}


# ---------- 자동 확장 인터페이스(구현은 레인 R 결과 뒤. 이번 단계는 형식과 읽고 쓰는 함수만) ----------
@dataclass
class ExpansionRequest:
    id: str
    name: str
    note: str | None
    reason: Literal["pending", "regenerate"]
    removed_aliases: list[str] = field(default_factory=list)  # 확장기가 다시 넣지 않게


def expansion_requests(d: Path | None = None, config_dir: Path | None = None) -> list[ExpansionRequest]:
    """확장할 키워드: 켜져 있고 pending이거나 다시 만들기 요청이 남은 것. nightly 첫 단계 확장기가 부른다."""
    from . import config

    d = d or admin_dir()
    config_dir = config_dir or config.ROOT / "config"
    effs = effective_keywords(_base_raw(config_dir, "keywords.yaml"), _base_raw(config_dir, "filter.yaml"),
                              read_user_keywords(d), read_managed(d))
    out = []
    for e in effs:
        if not e.enabled:
            continue
        if e.source == "pending":
            out.append(ExpansionRequest(e.id, e.name, e.note, "pending", e.removed_aliases))
        elif e.regenerate_pending:
            out.append(ExpansionRequest(e.id, e.name, e.note, "regenerate", e.removed_aliases))
    return out


def write_managed(kid: str, entry: ManagedKeyword, d: Path | None = None) -> None:
    """확장 결과 한 개를 keywords_managed.yaml에 쓴다(원자적 교체). 실패한 키워드는 쓰지 않는다(이름만으로 계속 동작)."""
    d = d or admin_dir()
    cur = read_managed(d) or ManagedKeywords()
    cur.keywords[kid] = ManagedKeyword.model_validate(entry.model_dump())
    write_atomic(d / MANAGED_FILE, dump_yaml(cur.model_dump(exclude_none=True)))


def dump_yaml(data: Any) -> str:
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
