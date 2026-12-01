# ADMIN 설계: 소스·키워드 관리와 정렬 (`/admin/`)

> 2026-11-30, 레인 A(`final-admin`). 이번 회차는 설계와 화면 시안까지이고, 구현은 사용자가 시안을 고른 뒤에 한다. 요구 원문은 기획 문서 121 A절과 11/30 추가 요구(소스 추가 때 시험 수집 → 유형 판별 → 등록 가능 여부)다.
> 저장소가 공개라서 이 문서에는 메일 주소, Cloudflare 계정·앱 id를 적지 않았다. 실제 값은 홈서버 문서(`~/Claude/projects/infra/README.md`)에 있다.

## 0. 한눈에

| 항목 | 결정(제안) |
|---|---|
| 공개 범위 | 브리핑(`/`, `/week/`, `/topic/`, `/sources/`, `/keywords/`)은 지금처럼 공개. `/admin/` 아래만 Cloudflare Access로 잠근다 |
| 서버 | 맥 `127.0.0.1:8790`에서 도는 표준 라이브러리 Python 서버 한 개(`trendsit admin serve`). **8792는 지금 임시 앱 `bake`가 쓰고 있어** 8790을 제안한다(9장 Q4) |
| 사용자 설정 | 저장소 기본값(`config/*.yaml`)은 그대로 두고, 바꾼 값만 `data/admin/*.yaml`에 둔다. `config.load()`가 읽을 때 얹는다 |
| 적용 시점 | 키워드·소스는 다음 nightly(02:00), 정렬 가중치는 다음 weekly(월 07:00). 이미 발행한 주는 바뀌지 않는다 |
| LLM | 화면과 관리 서버는 LLM을 부르지 않는다. 순위 미리보기는 저장된 재료의 산술, 소스 판별은 규칙 |
| 실행 기록 | 공개 `/runs/`를 `/admin/runs/`로 옮긴다. 공개 내비의 "실행 기록" 탭을 뺀다 |
| 정렬 | 새 설정 `mode: lexicographic`(지금 규칙 그대로)이 기본. 가중합은 `mode: weighted`로 켤 때만 |

## 1. 지금 설정이 읽히는 곳 (코드 확인)

모든 설정은 `trendsit/core/config.py` `load(name, config_dir=None)` 한 곳에서 읽는다. 경로는 `config_dir or ROOT / "config"`이고 `ROOT`는 저장소 루트다. 실행 폴더(`trendsit-run`)는 밤마다 `scripts/run_ops.sh`가 `git reset --hard origin/main`을 하므로, **사용자 설정을 저장소 안 파일에 쓰면 다음 실행 때 지워지거나 충돌한다.** `data/`는 git 밖이고 실행 폴더에서 작업 폴더 `data/`로 가는 심볼릭 링크라 관리 서버와 nightly가 같은 파일을 본다.

| 설정 | 읽는 코드 | 언제 | 무엇에 쓰나 |
|---|---|---|---|
| `keywords.yaml` 별칭·제외어 | `collect/run.py` 48행 → `collect/keywords.py` `KeywordMatcher` | nightly collect(글을 받을 때 1회) | `items.filter_status`·`filter_reason`·`score`, `item_keywords` 저장 |
| 〃 | `filter/rematch.py` (`trendsit text rematch`, `cli_text.py` 37행) | 손으로 실행할 때만. **nightly에 없음** | 저장된 글에 키워드 판정 다시 적용(네트워크 없음) |
| 〃 id·정본 | `summarize.py` 37·52행 | nightly summarize | 요약 카드 입력의 키워드 목록 |
| 〃 정본 | `deep/plan.py` 112·117행(`cli_text.py` 225행) | nightly plan | 편집 계획 입력 |
| 〃 별칭 | `brief/aliases.py` 155·223행 | weekly | 별칭 표(approved, keyword_id) |
| 〃 | `export.py` 174행 | export | 공개 `/keywords/` 쪽 |
| `filter.yaml` 관심사 설명(`interests`) | `filter/embed.py` `embed_interests`(136행) ← `run_filter` | nightly filter. **매 실행마다 쿼리 임베딩 13개를 새로 계산**(캐시 없음) | 관련성 점수 = 관심사와의 코사인 최댓값 |
| 〃 | `brief/pipeline.py` 166행, `brief/weekly.py` 115행 → `cluster.interest_similarity` | weekly | 선별 동점 깨기(관심 유사도), 영상 자리 |
| `filter.yaml` 문턱 | `filter/embed.py` `decide`(147행) | nightly filter | keep / drop / rescued |
| `sources.yaml` | `collect/run.py` 47행 → `sync_sources`(DB `sources` 표) | nightly collect | 수집 대상. **DB `sources.enabled` 칸은 있지만 아무도 쓰지 않는다**(항상 1) |
| 〃 | `export.py` 117행, `collect/report.py` 52행 | export·리포트 | 공개 `/sources/` |
| `brief.yaml` `select` | `brief/pipeline.py` 60행 → `select.load_candidates` | weekly | 편집장 입력 상한 20 |
| 〃 `cluster` | `brief/cluster.py` | weekly | 묶기 문턱 |
| (참고) eval | `eval/relevance_common.py` 20행이 `config/keywords.yaml`을 **직접** 연다 | 평가 | 평가는 기본값으로 재현해야 하므로 덮어쓰기를 적용하지 않는 쪽이 맞다 |

임베딩 캐시: 글 임베딩(`item_embeddings`)은 입력 텍스트 해시로 재사용한다. 그래서 **정의 문장을 바꿔도 글 임베딩은 다시 계산하지 않고, 쿼리 13개만 다음 nightly에서 다시 계산된다**(로컬 Qwen3-Embedding, 몇 초). 묶기용 `member_embeddings`도 정의 문장과 무관하다.

## 2. 사용자 설정: 저장 위치와 병합 규칙

### 2.1 위치
- `data/admin/keywords.yaml`, `data/admin/sources.yaml`, `data/admin/rank.yaml`. 없으면 기본값 그대로
- 바꿀 때마다 직전 파일을 `data/admin/history/<시각>-<파일>.yaml`로 남긴다(되돌리기, 최근 50개)
- 쓰기는 임시 파일 → `os.replace`(원자적). nightly는 단계마다 하위 프로세스로 `config.load()`를 부르므로 반쯤 쓴 파일을 읽지 않는다
- 경로는 환경 변수 `TRENDSIT_ADMIN_DIR`로 바꿀 수 있게 하고(테스트용), 기본은 `ROOT/data/admin`

DB 표가 아니라 파일로 두는 이유: 설정 검증이 이미 pydantic 모델(파일 단위)로 되어 있고, `check-config`와 diff·되돌리기가 쉽다. 사용자는 1명이라 동시 쓰기는 파일 잠금 하나로 충분하다.

### 2.2 병합 규칙 (`config.load()` 안, `model_validate` 직전)

```
load(name, config_dir=None, overlay=True)
  data = 기본 yaml
  if overlay and config_dir is None and name in OVERLAY_FILES:
      data = merge(name, data, read(ADMIN_DIR / name))
  return FILES[name].model_validate(data)
```
- `config_dir`을 직접 넘기는 테스트·eval은 덮어쓰기를 적용하지 않는다(지금 테스트가 그대로 통과)
- 덮어쓴 결과가 검증에 실패하면 **그 파일만 기본값으로 돌아가고** nightly 기록에 attention을 남긴다(관리 서버는 검증 실패 설정을 저장하지 않으므로 손으로 고친 경우만 해당)

| 파일 | 사용자 설정 모양 | 규칙 |
|---|---|---|
| keywords | `keywords: {<id>: {canonical, aliases, definition, enabled}}`, `exclude: {add: [...], remove: [...]}` | **키워드 id 단위 통째 치환.** 기본값에 있는 id면 그 항목을 사용자 것으로 바꾸고, 없는 id면 끝에 더한다. `enabled: false`면 목록에서 뺀다. 제외어는 기본값 + add − remove |
| filter(관심사) | keywords 덮어쓰기의 `definition` | `FilterConfig.interests`에서 같은 keyword_id의 `text`를 바꾼다. 꺼진 키워드는 관심사에서도 뺀다. 새 키워드는 정의 문장이 필수(10~300자) |
| sources | `enabled: {<id>: false}`, `priority: {<id>: 높음}`, `added: [<TextSource·유형 스키마 항목>]`, `tracked: {add, remove}` | 꺼진 소스는 목록에 남기고 `enabled: false`(새 칸)로 표시. 수집기는 건너뛰고 `sync_sources`가 DB `sources.enabled=0`을 쓴다. 추가 소스는 레인 S의 유형 스키마로 검증 |
| rank(새 파일) | `mode: lexicographic | weighted`, `weights: {relevance, sources, interest, recency, priority}` | 기본 `config/rank.yaml`(mode lexicographic) 위에 칸 단위로 얹는다 |

통째 치환을 고른 이유: "별칭 추가·삭제 목록"을 따로 두면 기본값이 바뀌었을 때 결과를 예측하기 어렵다. 대신 화면에 "기본값과 다름" 표시와 기본값 diff를 보여 주고 "기본값으로" 버튼을 둔다.

### 2.3 키워드를 바꾸면 무엇이 언제 다시 계산되나

| 바꾼 것 | 다음 nightly에서 | 지난 글 | 비용 |
|---|---|---|---|
| 별칭·제외어 | 새로 받는 글에 적용(collect) | 기본은 소급 안 함. 관리 화면은 저장 전에 **지난주 글에 대한 dry-run 재판정**(KeywordMatcher를 DB 읽기 전용으로)으로 "통과가 몇 건 바뀌는지"만 보여 준다 | 0 |
| 정의 문장 | filter가 쿼리 임베딩 13개 재계산, 그날 범위 글의 관련성 점수가 새 기준으로 | 소급 안 함 | 0(로컬) |
| 켜기·끄기 | 별칭 판정·관심사·별칭 표·묶기 공유 키워드에서 빠짐 | 소급 안 함 | 0 |
| 새 키워드 | 위 전부 | 소급 안 함 | 0 |

소급 적용(지난 7일 rematch + filter 재실행 + 새로 통과한 글 요약)은 요약 단계에서 LLM 비용이 생겨서 기본에서 뺐다(9장 Q2). 하게 되면 nightly 맨 앞에 `rematch --since <7일 전>` → `filter --since` → `summarize --since`를 한 번만 넣는 "재처리 요청" 플래그로 한다.

### 2.4 적용 대기 표시
nightly가 시작할 때 쓴 덮어쓰기 파일들의 해시를 `runs.summary_json.config_overlay`에 남긴다. 관리 화면은 지금 파일 해시와 마지막 nightly 해시가 다르면 "적용 대기"로 보여 준다(시안의 적용 대기 블록).

## 3. 정렬: 지금 규칙과 가중치를 넣을 지점

### 3.1 지금 규칙 (코드 확인)
- 점수 `brief/cluster.py` `score()`(251행): `(3 − 최고 관련성 등급)×1000 + min(그 등급 항목 수, 9)×100 + 채널 수×10 + min(근거 수, 9)`. 숫자 하나로 만든 **사전식 정렬**이다
- 후보 순서 `brief/select.py` `score_key`(57행): `(-score, -관심 유사도, cluster_id)`. 관심 유사도는 동점 깨기
- 이 순서가 쓰이는 곳은 세 군데다
  1. `load_candidates`(97~119행): 상위 `max_candidates`(20)만 편집장에게. **20위 경계를 정한다**
  2. `fallback_plan`(324행): 편집장이 실패했을 때 점수 순 상위 N
  3. 편집장 입력은 cluster_id 순서로 다시 섞어 넘기고(위치 편향 방지), **최종 토픽 순서(rank)는 편집장 LLM이 정한다**
- 실측(11월 4주차 W48, 묶음 250개, DB 읽기 사본): 관련성 높음 93·중간 124·낮음 33, 근거 9개 이상 236개, 채널 수 2 이상 0개, 최고 등급 항목 수 2 이상 14개. 그래서 **3119점 동점이 86개**이고 3219점은 6개뿐이라, 편집장 입력 20개 중 14자리는 관심 유사도 동점 깨기가 정했다. 채널 수·근거 수 항목은 사실상 쓰이지 않는다

### 3.2 가중합 (제안)
기준 5개를 0~1로 맞춘 뒤 가중합. 가중치 합이 100이 아니어도 비율로 계산한다.

| 키 | 이름 | 0~1 변환 | 재료 |
|---|---|---|---|
| relevance | 관련성 | 최고 등급: 높음 1, 중간 0.5, 낮음 0 | 요약 카드 relevance(`Member.relevance`) |
| sources | 독립 출처 수 | 서로 다른 `items.source_id` 수, 3곳 이상 1 | 구성원 item_id → source_id |
| interest | 관심 유사도 | (cos − 0.45) / 0.20, 0~1로 자름 | `cluster.interest_similarity`(이미 계산) |
| recency | 최신성 | 1 − (주 마지막 날 − 가장 새 글 날짜)/7일 | `items.published_at` |
| priority | 소스 우선순위 | 구성원 소스 중 최고(높음 1, 보통 0.5, 낮음 0) | 소스 덮어쓰기 `priority`(기본 보통) |

118 5장 목록의 "중복"은 넣지 않았다. 묶기가 이미 같은 사건을 합치고, 과거 토픽과의 중복은 편집장이 relation으로 판단한다(9장 Q10).

### 3.3 넣을 지점
- 새 모듈 `trendsit/brief/rank.py`: `features(cands, ev, sims, prio) -> dict[cluster_id, Features]`, `order(cands, feats, cfg) -> list`
- `select.load_candidates`와 `fallback_plan`이 `score_key` 대신 `rank.order`를 쓴다. `mode: lexicographic`이면 `rank.order`가 지금 `score_key`를 그대로 부른다(회귀 테스트로 W46~W48 순서 동일 확인)
- `cluster.score()`와 DB `clusters.score`는 바꾸지 않는다(실행 기록·리포트가 쓰는 값)
- 최종 토픽 순서는 그대로 편집장 몫. 코드가 최종 순서까지 정하게 할지는 9장 Q1

### 3.4 미리보기를 LLM 없이 계산하는 법
1. weekly 선별 단계가 끝날 때 묶음별 특징(위 5개 원재료 + 지금 점수 + 발행 여부·순위)을 `data/admin/rank_features/<주>.json`에 저장한다. 250개 × 몇 칸이라 수십 KB
2. 지난 주차용으로 한 번 채우는 CLI `trendsit admin features --week 2026-W48`: DB 읽기 + 로컬 임베딩(관심 유사도)만, LLM 없음. 이번 시안의 순위 데이터가 이 방식으로 만든 것이다(`/tmp` DB 사본, 운영과 같은 `interest_similarity`)
3. 관리 서버의 미리보기는 이 JSON에 가중치를 곱해 정렬하는 산술뿐이다(250개, 1ms 단위). 결과: 새 순위, 지금 순위 대비 이동, 20위 경계 안팎으로 넘나든 묶음, 지난주 발행 토픽 중 20위 안에 남는 수
4. 시안 계산 예(가중치 40·30·15·10·5): 편집장 입력 20개 중 5개 교체, 발행 토픽 10개 중 8개 유지. 지금 규칙을 흉내 낸 50·25·15·5·5도 4개가 바뀐다. 즉 **가중합은 기본값이라도 지금과 결과가 다르다.** 그래서 기본은 lexicographic이고, 가중합의 첫 값은 평가셋 dev로 조정한 뒤 켜는 것을 권한다(9장 Q3)

## 4. API

모두 `/admin/` 아래, JSON, 쓰기는 2.1의 원자적 쓰기. 화면 HTML도 같은 서버가 낸다.

| 메서드·경로 | 하는 일 |
|---|---|
| GET `/admin/`, `/admin/keywords`, `/admin/sources`, `/admin/sources/new`, `/admin/rank`, `/admin/alerts` | 화면(고른 시안 구조) |
| GET `/admin/runs/…` | 옮긴 실행 기록(정적 파일, 5장) |
| GET `/admin/api/state` | 적용 대기, 기본값과의 차이, 마지막 nightly·weekly, 지난주 수치 |
| GET `/admin/api/keywords` | 기본값 + 덮어쓰기 병합 결과, 키워드별 지난주 건수·통과 수, "기본값과 다름" |
| POST `/admin/api/keywords` · PUT `/admin/api/keywords/{id}` | 추가·수정(정본, 별칭, 정의 문장, 켜짐) |
| DELETE `/admin/api/keywords/{id}` | 사용자 항목 지우기(기본 키워드면 기본값으로 돌아감, 추가 키워드면 삭제) |
| POST `/admin/api/keywords/preview` | 저장 전 dry-run: 지난주 글에 새 별칭·제외어를 적용했을 때 통과 변화 수(읽기 전용) |
| PUT `/admin/api/exclude` | 제외어 add/remove |
| GET `/admin/api/sources` | 유형·상태별 목록(20~40곳 가정), 지난주 건수, 마지막 수집 상태(`fetch_log`) |
| PATCH `/admin/api/sources/{id}` | 켜짐, 우선순위, 유형별 설정(하루 최대·점수 문턱 등) |
| POST `/admin/api/sources/probe` | **시험 수집**: `{url}` → `{type, ok, reason, facts, sample[≤10]{date,title,has_body,keyword_pass}, knobs_default, probe_id}`. 판별·수집 모듈은 레인 S |
| POST `/admin/api/sources` | `{probe_id, id, name, knobs}`로 등록. 판별 결과를 다시 계산하지 않고 probe_id(10분 유효)의 결과를 쓴다 |
| DELETE `/admin/api/sources/{id}` | 추가한 소스만 지우기(기본 소스는 끄기만) |
| GET `/admin/api/rank?week=` | 지금 설정, 그 주 특징 파일 유무 |
| POST `/admin/api/rank/preview` | `{weights, week}` → 3.4의 결과 |
| PUT `/admin/api/rank` | mode·가중치 저장 |
| GET `/admin/api/history` · POST `/admin/api/revert` | 바꾼 이력, 되돌리기 |
| `/admin/api/push/*` | 레인 P 구독 모듈을 여기에 붙인다 |

### 4.1 소스 추가 흐름 (11/30 추가 요구)
화면: 주소 입력 → 시험 수집 → **판별 결과 카드**(유형, 등록 가능/불가, 판별 근거 한 줄, 수치) → 최근 글 미리보기(날짜·제목·본문 유무·키워드 통과) → 유형별 설정(하루 최대, 점수 문턱) → 저장. 저장하면 다음 nightly부터 수집.

- 유형 판별은 규칙만: 주소 패턴(news.ycombinator.com, rss.arxiv.org/rss/<분류>, youtube.com/@…, github.com/<o>/<r>/releases.atom, Substack·Ghost 피드) → 응답 Content-Type과 루트 요소(RSS·Atom) → 항목 본문 길이(전문 / 요약만). 어느 것에도 맞지 않으면 "지원하지 않는 유형"으로 거절한다. HTML 페이지는 `<link rel="alternate" type="application/rss+xml">`가 있으면 그 피드로 다시 판별하고, 없으면 거절(임의 웹페이지 긁기는 범위 밖)
- 유형 스키마(초안, 확정은 레인 S): RSS·Atom 전문 / RSS·Atom 요약(본문은 링크에서 trafilatura) / 뉴스레터 아카이브 피드 / arXiv 분류(하루 최대, 교차 게재 포함 여부) / Hacker News 공식 API(점수 문턱, 하루 최대) / YouTube 채널(기존) / GitHub 릴리스·트렌딩(기존). GeekNews의 날짜별 목록은 전용 수집기라 새로 추가할 수 없다
- 실측 예(시안에 넣은 것, 11/30에 실제로 받음): Hugging Face 블로그 피드는 RSS 2.0에 설명 칸이 비어 "요약만"으로 판별, 11/23~29 글 8개 중 제목 키워드 통과 5개. Hacker News 상위 30개 중 점수 100 이상 15개, 그중 제목 키워드 통과 3개라 점수 문턱·하루 최대가 필요하다. arXiv cs.CL 피드는 일요일이라 0건(주말 공지 없음)이라 "확인 필요"로 표시할 경우다. anthropic.com/engineering은 HTML이고 피드 링크가 없어 등록 불가
- 판별 모듈 `probe(url) -> ProbeResult`와 유형별 수집기는 레인 S가 만든다. 관리 서버는 이 함수를 부르고 결과를 그대로 보여 준다. 응답 계약은 위 표의 probe 줄

## 5. 실행 기록을 `/admin/` 안으로

- 지금: `site_src/build.py` `build_into`가 끝에서 `build_runs.render_all`을 불러 `site/runs/…`를 만든다(549행). 공개 내비 `TABS`(25행)에 "실행 기록"이 있다. 링크는 `build_runs.py`의 `/runs/` 경로들(16·52·122~129·215행)
- 바꿀 것
  1. `build_runs.render_all`의 출력 폴더를 `site_admin/runs/`로(공개 서버 8788이 내는 `site/` 밖), 경로 접두어를 `/admin/runs/`로. `run_path` 등 6곳
  2. `TABS`에서 runs 항목 삭제. 관리 화면 셸에서 링크
  3. `site_src/check.py`: A7(runs 페이지 존재)은 `site_admin/` 기준으로 옮기고, 공개 `site/`에 `runs/`가 없고 `/runs/` 링크가 0개인지 검사 추가. C-4·C-9·S7a 검사(`_check_s7a_runs`)는 대상 폴더만 바꿈
  4. `site/runs/index.html` 한 장만 남겨 `/admin/runs/`로 meta refresh(옛 링크용, Access 로그인으로 감). 원하지 않으면 404
  5. 관리 서버가 `/admin/runs/`를 `site_admin/runs/`에서 정적 파일로 낸다(경로 정규화 후 폴더 밖 접근 거부)
  6. 문서: README의 `/runs/` 안내, `docs/CONTEXT.md`
- `data/site.json`의 runs 칸은 `site/` 밖이라 공개되지 않는다(지금도 마찬가지)

## 6. Access와 터널 구성 절차 (실행하지 않음, 메인이 한다)

순서가 중요하다. **Access를 먼저 만들고 나서 터널 규칙을 넣는다.** 반대로 하면 잠깐 공개된다.

1. 관리 서버를 launchd `com.jiseop.trendsit-admin`으로 띄운다(`127.0.0.1:8790`만 바인딩, 로그 `~/Library/Logs/trendsit-admin.log`). 실행 폴더 코드가 밤마다 바뀌므로 nightly 끝(`_rebuild_after` 뒤)이나 launchd 재시작으로 새 코드를 읽게 한다(9장 Q7)
2. Access 앱 하나 추가: self-hosted, 도메인 `trendsit.jiseop.com/admin`(경로 앱), 기존 앱들과 같은 정책(본인 메일만, One-time PIN, 세션 1개월). 만드는 API 호출은 홈서버 문서의 "새 앱 붙이는 절차" 1)과 같고 `domain`만 경로를 포함한다. 앱의 AUD 태그를 `~/.config/trendsit/admin_access.json`에 적는다(서버 검증용)
3. 확인(아직 터널 규칙 전): `curl -s -o /dev/null -w "%{http_code}" https://trendsit.jiseop.com/admin/` → 302, `/` → 200
4. `~/.cloudflared/config.yml`에서 trendsit 규칙 **위에** 경로 규칙을 넣는다
   ```yaml
   - hostname: trendsit.jiseop.com
     path: ^/admin(/.*)?$
     service: http://127.0.0.1:8790
   - hostname: trendsit.jiseop.com
     service: http://127.0.0.1:8788
   ```
   `cloudflared tunnel ingress validate` → `cloudflared tunnel ingress rule https://trendsit.jiseop.com/admin/keywords`(8790이 나와야 함), `…/`(8788) → `launchctl kickstart -k gui/$(id -u)/com.cloudflare.cloudflared`
5. 확인: 로그인 없이 `/admin`, `/admin/`, `/admin/api/state`, `/admin/runs/`, `/%61dmin/`, `//admin/`, `/ADMIN/` 모두 302 또는 404(200이면 즉시 터널 규칙을 지운다). `/`, `/week/…`는 200
6. 홈서버 문서의 서브도메인 표·포트 표에 8790과 `/admin` 경로 앱을 적는다

경로 정규화가 Access와 터널에서 다를 가능성에 대비해 **관리 서버도 직접 확인한다**: 모든 요청에서 `Cf-Access-Jwt-Assertion` 헤더의 JWT를 Access 공개 키(`https://<팀>.cloudflareaccess.com/cdn-cgi/access/certs`, 1시간 캐시)로 검증하고 `aud`가 2번의 AUD 태그와 같을 때만 응답한다. 없거나 틀리면 403. 지금 의존성에 JWT 라이브러리가 없어 선택 묶음 `admin = ["pyjwt[crypto]"]`을 더한다(9장 Q5).

## 7. 보안

| 위험 | 대응 |
|---|---|
| 경로 앱 우회 | 6장 5의 우회 주소 확인 + 서버 JWT 검증. 서버는 127.0.0.1만 바인딩 |
| CSRF | 쓰기는 JSON 본문만(`Content-Type: application/json` 아니면 415, 교차 출처면 사전 요청이 생겨 거절됨). `Origin`이 `https://trendsit.jiseop.com`이 아니면 403, `Sec-Fetch-Site`가 있으면 `same-origin`만. 추가로 화면에 심은 토큰을 `X-Admin-Token` 헤더로 이중 제출(쿠키와 대조). Access 쿠키의 SameSite 설정에 기대지 않는다 |
| 입력 검증 | 저장 전에 병합 결과를 기존 pydantic 모델로 검증. 키워드 id `^[a-z0-9-]{2,40}$`, 별칭 1~60자·최대 50개·제어 문자 금지, 정의 문장 10~300자, 제외어 1~30자·최대 100개, 가중치 0~100 정수, 본문 64KB 상한, 알 수 없는 칸 거절(`extra="forbid"`) |
| RSS 미리보기 SSRF | 기존 `collect/fetch.py` `Fetcher`를 그대로 쓴다: 이름을 풀어 공인 주소만 허용(`check_address`: 사설·루프백·링크 로컬·멀티캐스트·예약·site-local 거절), 검사한 IP로만 연결(DNS 재바인딩 방지, `PinnedBackend`), 자동 리다이렉트 끔(따라갈 때마다 다시 검사, 최대 3번), 5MB 상한, 시간 제한, Content-Type 허용 목록. 추가로 http/https만, 포트 80·443만, 시험 수집은 5초에 1번, 쿠키·인증 헤더 안 보냄 |
| 저장 파일 경로 | 파일 이름은 코드 상수만. 사용자 입력으로 경로를 만들지 않음. 정적 파일은 정규화 후 `site_admin/` 밖이면 404 |
| 비밀 | 관리 화면과 API는 키·토큰을 읽지도 내보내지도 않는다. 오류 응답에 경로·추적을 넣지 않는다(공개 사이트 C-4 금칙과 같은 기준) |
| 실수 | 모든 쓰기는 이력에 남기고 되돌리기 제공. 기본 소스·키워드는 끌 수만 있고 지울 수 없다 |

## 8. 테스트 계획

| 층 | 무엇 | 어디 |
|---|---|---|
| 단위 | 병합 규칙: 치환, 추가, 끄기, 제외어 add/remove, 정의 문장 → interests, 꺼진 키워드의 관심사 제외, 검증 실패 시 그 파일만 기본값 + attention | `tests/test_admin_overlay.py` |
| 회귀 | 덮어쓰기 폴더가 비었을 때 `config.load` 결과가 지금과 같음. 기존 `uv run pytest` 전부 통과 | 기존 |
| 단위 | 소스 `enabled: false`면 수집기가 건너뛰고 `sources.enabled=0`, `--source`로 꺼진 소스를 지정하면 안내 | `tests/test_admin_sources.py` |
| 회귀 | `mode: lexicographic`의 후보 순서가 W46~W48 스냅숏에서 지금 `score_key`와 한 칸도 다르지 않음 | `tests/test_rank.py` |
| 단위 | 가중합 계산(픽스처 5개 묶음), 0~1 변환 경계, 가중치 합 0 처리 | 〃 |
| 서버 | JWT 없음·aud 다름 → 403, Origin 다름·헤더 없음 → 403, JSON 아님 → 415, 64KB 초과 → 413, 검증 실패 → 422(칸 경로 포함), 정적 경로 `..` → 404 | `tests/test_admin_server.py`(가짜 JWT 키) |
| SSRF | probe 대상이 127.0.0.1, 10.0.0.1, 169.254.169.254, [::1], 사설로 풀리는 이름, 사설로 가는 리다이렉트 → 모두 거절 | 기존 `test_s3_dns.py` 방식 재사용 |
| 빌드 | 공개 `site/`에 `runs/`·`/runs/` 링크 0, `site_admin/runs/` 페이지 수가 지금과 같음 | `site_src/check.py` |
| 화면 | WebKit 390×844·PC 1280: 키워드 편집 저장, 소스 끄기, 시험 수집 → 저장, 가중치 → 미리보기. 린터 FAIL 0 | playwright(WebKit) |
| 운영 | 6장 3·5의 curl 확인표, 아이폰 Safari에서 Access 로그인 → 키워드 1개 수정 → 다음 nightly 기록의 `config_overlay` 해시 확인 | 수동 |

## 9. 단계 나누기 (크기는 이 저장소의 지난 스펙 규모 기준 추정)

| 단계 | 내용 | 크기 |
|---|---|---|
| 1. 설정 표면 + 서버 뼈대 | `config.load` 덮어쓰기(2장), 소스 `enabled`, `config_overlay` 해시 기록, 관리 서버(JWT·CSRF·정적), 키워드·소스 API와 화면(고른 시안), 실행 기록 이전(5장), Access·터널(6장, 메인) | M, 코드 약 700~900줄 + 테스트 300줄, 1.5~2일 |
| 2. 정렬 | `config/rank.yaml`, `brief/rank.py`, weekly 특징 저장 + 지난 주차 채우기 CLI, 미리보기 API·화면, lexicographic 회귀 | M, 약 400~500줄 + 테스트 200줄, 1~1.5일 |
| 3. 연결 | 레인 S `probe` 연결(시험 수집 화면), 레인 P 구독 모듈 장착, 키워드 dry-run 미리보기, 되돌리기 화면 | S~M, 약 300줄, 1일(레인 S·P 완료 후) |

## 10. 미결 질문 (사용자·메인)

1. 가중치가 정하는 범위: 지금 설계는 "편집장에게 넘길 20개 + 대체 계획"까지다. 최종 토픽 순서도 코드(가중합)가 정하게 할까, 편집장 순서를 유지할까
2. 키워드·정의 문장 변경을 지난 7일 글에 소급할까(요약 LLM 비용 발생), 앞으로 받는 글에만 적용할까(설계 기본)
3. 가중합을 언제 켤까: 기본은 지금 규칙(lexicographic). 첫 가중치를 평가셋 dev로 맞춘 뒤 켤지, 화면에서 바로 켤 수 있게 할지
4. 포트: 명세의 8792는 임시 앱 bake가 쓰는 중. 8790으로 갈지, bake 정리 후 8792를 쓸지(레인 P도 같은 포트를 가정했을 수 있음)
5. 서버 JWT 검증을 위한 의존성(`pyjwt[crypto]`) 추가를 허용할지
6. 공개 `/sources/`·`/keywords/` 쪽을 그대로 공개할지(사용자 설정이 얹힌 키워드 정의가 공개됨)
7. 관리 서버의 코드 갱신: 실행 폴더가 밤마다 `reset --hard`된다. nightly 끝에 관리 서버를 재시작할지, 관리 서버를 작업 폴더에서 돌릴지
8. 정의 문장 변경의 효과를 저장 전에 미리 보고 싶은가(관리 서버가 임베딩 모델을 메모리에 올려야 함, 약 1.2GB)
9. 118 5장의 정렬 기준 "중복"을 넣을지(3.2에서 뺀 이유 참고)
10. 소스를 끈 뒤 이미 받은 그 소스 글: 그 주 묶기·선별에 그대로 둘지(설계 기본) 뺄지
11. 시안 A·B·C 중 무엇(또는 축 조합)으로 갈지

## 11. 시안

- 위치: `.screen-studio/`(brief.md, draw.json, data.js, drafts/A·B·C.html, compare.html, 시안비교.html, shots-webkit/) — 커밋하지 않은 작업 파일. 폰에서 볼 묶음은 저장소 밖 `~/Claude/projects/trendsit-wt/admin-시안/`
- 데이터: 키워드 13개·소스 9곳은 설정·DB 실측, 소스 후보 10곳(arXiv·HN·뉴스레터 등)은 **미등록 예시로 표시**(수치 없음), 순위는 W48 후보 실측 + 3.2 제안식, 시험 수집은 11/30 실제 응답
- 디자인: 저장소 토큰(`site_src/tokens.css`) 그대로, Pretendard 400·500, 무채색 + 형광 하나. 공개 디자인 문서 4.4는 관리 화면에 "조작 요소를 두지 않는다"고 했으므로, 버튼·입력·스위치·시험 수집 카드는 새 컴포넌트로 디자인 문서에 추가해야 한다(구현 1단계)

## 12. 1단계 구현에서 바뀐 것 (11/30, 메인 결정 반영)

| 설계 | 구현 | 이유 |
|---|---|---|
| 키워드 덮어쓰기 = 정본·별칭·정의 문장 통째 치환(2.2) | 사람 칸(`name`, `note`, `enabled`, `removed_aliases`, `regenerate_requested_at`)과 시스템 칸(`keywords_managed.yaml`: `for_name`, `definition`, `aliases`, `generated_at`)을 나눔. 출처는 `auto` > `default`(기본 키워드, 이름 그대로) > `pending`(별칭 = 이름 하나, 정의 = 이름으로 만든 임시 문장) | 사용자 결정: 사람은 이름만, 정의·별칭은 시스템 관리 |
| 별칭 1개 이상 | 0개 허용(`Keyword.aliases`), 상한 50 | 관련성 실험이 별칭 단계를 없앨 수 있음. 다 빼면 키워드 매칭 없이 임베딩 판정만 |
| `POST /admin/api/keywords/preview`(별칭·제외어 dry-run) | `GET /admin/api/keywords/{id}/preview?remove=` | 키워드 단위, 사람이 할 수 있는 조작(별칭 하나 빼기)에 맞춤 |
| JWT 없거나 틀리면 403 | 없음 401, 틀림 403 | 메인 결정 |
| 소스 덮어쓰기 `added: [...]` | `added_text`, `added_video`, `options`(유형별 설정), `tracked: {add, remove}` | 프로브 제안이 글·영상·추적 레포 세 모양 |
| `sync_sources`가 꺼진 소스에 `enabled=0` | 그대로(이미 DB에 있는 행만, 다시 켜면 1). 영상 소스에도 `enabled`·`priority` 칸 추가 | 레인 S가 꺼진 새 유형은 DB에 올리지 않기로 한 것 유지 |
| 적용 대기 = 마지막 nightly 해시 | 범위가 있는(days가 빈 것이 아닌) 마지막 nightly의 `config_overlay.hash`와 비교. 덮어쓰기가 없으면 기록하지 않음 | 주간 실행 앞의 범위 없는 nightly는 아무것도 적용하지 않음 |

## 13. B단계에서 정한 것·바뀐 것 (12/1, 브랜치 `final-admin2`)

| 항목 | 내용 |
|---|---|
| 화면 | 6개(`trendsit/admin/ui/`): 관리 홈(네 단계 흐름), 글 찾기, 기준 설정(키워드·제외어·정렬·토픽 수), 소스(사용·우선순위·시험 수집·등록), 실행 기록, 알림. 낱말·움직임 규칙은 DESIGN.md 4.6 |
| 정렬 기본 | `select.rank.mode: lexicographic`(설정 모델 기본값, `config/brief.yaml`은 그대로). 덮어쓰기가 없으면 `select.top_candidates`가 지금의 `score_key` 정렬 그대로(회귀 테스트 `test_admin_b.py`) |
| 가중치 정렬 | 관리 화면에서 저장할 때만 `data/admin/brief.yaml`에 `rank: {mode: weighted, weights}`. 가중치는 항목마다 독립(0~100), 저장값 그대로 두고 계산할 때 비율(÷합). 동점은 지금 규칙 순. 대체 계획(`fallback_plan`)도 같은 순서(`Candidate.rank_pos`) |
| 언급한 곳 수 | `brief/rank.py features`: 구성원의 서로 다른 출처(사이트) + 같은 원문 URL이라 구성원에서 빠진 글(`item_same_as`, 예: 원문을 링크한 GeekNews 글)의 출처. 3곳 이상 1. 지금 규칙의 묶기 점수(`cluster.score`)는 채널 수·근거 수를 쓰고 이 값은 쓰지 않는다 → 새 셈법은 가중치 정렬에서만 |
| 다룬 글 수 | `brief/rank.py features`(12/2 추가): 구성원 글·영상 수 + `item_same_as`로 빠진 같은 원문 글 수. 같은 매체의 여러 글도 센다. log2(n)/log2(8)로 0~1(8건 이상 1). 예전에 저장한 다섯 기준 가중치·특징 파일은 이 값이 0 |
| 소스 우선순위 | 소스 화면에서 소스마다 낮음·보통·높음(`sources.yaml` 덮어쓰기 `priority`). 정렬 기준 "소스 우선순위" = 구성원 소스 중 최고(높음 1·보통 0.5·낮음 0). 영상 소스를 높음으로 두면 가중치 정렬에서 앞으로 |
| 특징 파일 | weekly 선별 단계가 `data/admin/rank_features/<주>.json`(묶음 전체의 여섯 기준·지금 순서)을 남긴다. 지난 주차는 `trendsit admin features --week`(로컬 임베딩, LLM 없음) |
| 관련성 판정 정의 | 키워드를 끄면 `relevance_v2.interests`·`extra_aliases`에서도 빠지고, 이름을 바꾸거나 더하면 판정 정의 = 시스템 정의(없으면 이름 문장), 뺀 별칭은 보강 별칭에서도 뺀다. 이미 판정한 글은 다시 묻지 않으므로 비용은 그대로 |
| 토픽 수 | `data/admin/brief.yaml topics_max`(4~편집 후보 수). 예상 시간·비용 = 최근 주간 발행의 토픽당 실측 × 개수 |
| 알림 | `data/admin/notify.yaml`(브리핑 도착·실행 실패). 등록 기기가 없으면 켤 수 없음. 기기별 마지막 발송 성공·실패, 만료(404·410) 자동 정리 기록(`push/store.py`) |
| 실행 기록 이전 | `site_src/build.py`가 `site` 옆 `site_admin/runs`에 만들고(관리 서버가 `/admin/runs/…`로 냄), 공개 `site/`의 `/runs/`·`/sources/`·`/keywords/`는 `/`로 보내는 쪽 하나씩. 소스·키워드 v1 쪽은 관리 화면이 대신해 지움. `check.py` A7·S7a 검사를 두 폴더에 나눠 적용 |
| 소스 건수 | 지난주(발행된 주) 글 중 주간 발행 시작 전까지 들어온 글 + "늦게 온 글" 따로 |
| 화면 문구 | 짧은 명사형, 설명 문장 없음, 구현 사정은 문서에만(12/1 사용자 지적) |

### 13.1 언급한 곳 수와 권장 가중치 (12/2 실측, 실행 DB 사본 + 로컬 임베딩)

- 지금 규칙(`cluster.score`)은 출처 수를 세지 않는다: 관련성 등급 → 그 등급 항목 수 → 채널 수 ×10 → 근거 수. 같은 원문 URL을 링크한 커뮤니티 글은 `filter/dedupe.py`가 `item_same_as`로 잇고 `brief/evidence.text_members`가 기준 글만 구성원으로 쓰므로 묶음에 들어오지 않는다
- 가중치 정렬의 "언급한 곳 수"는 구성원의 서로 다른 사이트 + `item_same_as`로 빠진 같은 원문 글의 사이트를 센다(예: W48 "OpenAI and Cisco introduce Shirudo" = OpenAI 1 → OpenAI·GeekNews 2). 같은 사이트의 여러 기사는 1(예: W48 젠슨 황 묶음 = AI타임스 6건 → 1)
- W48 묶음 250개 중 출처 2곳 이상은 10개. 이 값을 크게 두면 여러 곳에서 다룬 묶음이 위로 오지만, 한 곳만 다룬 묶음끼리는 다른 기준으로 갈린다
- 특징 파일로 재현한 지금 순서의 위 20 = 실제 편집장 입력: W47·W48 20/20, W46 19/20(원인 미확인. W46 실행 뒤 관심사 설명이 바뀐 것으로 추정)
- 사용자 의도(언급 수 우선, 영상 우선)의 권장값: 관련성 10 · 언급한 곳 수 50 · 관심사 유사도 15 · 최신성 10 · 소스 우선순위 15 + 소스 화면에서 영상 소스(Tech Bridge) "높음". 이 값이면 편집 후보 20 중 W46 9개, W47 8개, W48 10개가 바뀐다(관리 화면 정렬 미리보기와 같은 계산)

### 13.2 다룬 글 수 추가 (12/2)

- 이유: 다섯 기준에는 양이 없어 한 매체가 여러 번 다룬 이슈가 밀렸다(W47 실제 토픽 "Anthropic 역대 최대 IPO" = AI타임스 글 5건 → 언급 1곳, 다섯 기준 기본값 11위 → 90위)
- 정규화: log2(n)/log2(8). 세 주 묶음 770개 중 718개가 1건이라 선형이면 대부분 0 근처에 몰리고, 상한이 없으면 한 매체 수십 건 이슈가 혼자 위를 차지한다
- 기본 정렬(덮어쓰기 없음)은 그대로 지금 규칙. 설정 기본값 `articles: 0`, 예전 저장값·주소(`?w=` 다섯 칸)·특징 파일은 0으로 읽는다
- 비교(W46~W48, 실행 DB 사본): 관련성 25 · 언급한 곳 수 20 · 다룬 글 수 25 · 관심사 유사도 20 · 최신성 5 · 소스 우선순위 5 + 영상 소스 보통이면 실제 토픽 30개 중 위 30 안 29개(지금 30, 다섯 기준 기본값 27), 위 20 안 24개(지금 29), 영상 위 20 10편(지금 10). IPO 토픽은 11위 그대로. 13.1의 권장값(영상 높음)은 이 값으로 바뀐다. 전체 표는 시안 폴더 `trendsit-wt/admin-design/rank.html`(저장소 밖)
