# 소스 유형 스키마 (2026-11-30, 레인 S)

소스를 새로 넣을 때 LLM 없이 코드가 판별·수집하도록 대표 유형을 닫힌 목록으로 정한다. 코드의 정본은
`trendsit/collect/source_types.py`(`TYPES`), 설정 검증은 `trendsit/core/config.py`(`TextSource`, `ArxivOptions`,
`HackerNewsOptions`). 여기 없는 모양은 등록하지 않는다(프로브가 거절).

## 1. 유형 표

| 유형 | 무엇 | sources.yaml 모양 | 필수 칸 | 유형별 설정(양 제어) | 상태 | 프로브가 등록 가능을 내나 |
|---|---|---|---|---|---|---|
| `feed_full` | 본문 포함 RSS/Atom | `text[].fetch: feed_full` | id, name, kind, feed | backfill(rss_only, day_archive + 사이트 파서), request_interval_s | 기존 | 예 |
| `feed_link` | 요약·제목만 있는 RSS/Atom, 본문은 링크에서 추출 | `text[].fetch: feed_summary`(요약 있음) 또는 `feed_title` | id, name, kind, feed | backfill(rss_only, list_pages + 사이트 파서), request_interval_s | 기존 | 예(본문 추출 실패율 40% 이하일 때) |
| `list_origin` | 날짜별 목록 + 원문 링크(GeekNews) | `text[].fetch: list_origin` + `backfill.day_archive` | id, name, kind, backfill.url_template, 사이트 파서 코드 | pages_per_day, request_interval_s | 기존·코드 전용 | 아니오(새 사이트는 파서 코드 필요) |
| `arxiv` | arXiv 분류별 새 논문(공식 RSS) | `text[].fetch: arxiv` + `arxiv: {categories, ...}` | id, name, kind, arxiv.categories | arxiv.max_per_day(기본 15), arxiv.announce_types(기본 `[new]`), enabled(기본 꺼짐) | 새로(기본 꺼짐) | 예 |
| `hackernews` | Hacker News 점수 문턱 이상 글(공식 검색 API) | `text[].fetch: hackernews` + `hackernews: {...}` | id, name, kind | hackernews.min_points(기본 150), hackernews.max_per_day(기본 10), include_self_posts(기본 끔), enabled(기본 꺼짐) | 새로(기본 꺼짐) | 예 |
| `github_releases` | 추적 레포 릴리스 | `github.tracked[].repo` | repo | 없음 | 기존 | 예 |
| `github_trending` | GitHub 트렌딩 주간 페이지 | `github.trending` | url | 없음(하나만) | 기존 | 아니오(이미 있음) |
| `youtube_channel` | 유튜브 채널(RSS + yt-dlp 메타데이터, 전사는 로컬) | `video[]` | id, name, channel_id, feed | backfill(rss_only, channel_listing) | 기존 | 예 |

- `enabled`는 모든 글 소스에 쓸 수 있다. 적지 않으면 기존 유형은 켜짐, 새 유형(`arxiv`, `hackernews`)은 꺼짐. 꺼진 소스는
  수집도, DB `sources` 등록도 하지 않고, `--source <꺼진 id>`는 오류
- `arxiv`, `hackernews`는 `feed`를 받지 않는다(공식 주소를 코드가 만든다). 백필 방법도 받지 않는다

## 2. 한 항목의 정규화

모든 글 유형은 `items` 한 행 + `item_texts`(본문) + `links`로 들어간다(기존 `TextCollector._save`). 칸별 출처:

| 유형 | 제목 | URL(`items.url`) | 발행 시각 | 본문 | 요약(`summary_feed`) | external_id | meta_json |
|---|---|---|---|---|---|---|---|
| `feed_full` | entry.title | entry.link | published/updated(없으면 추정 표시) | entry.content(HTML→텍스트) | entry.summary | URL 해시 | - |
| `feed_link` | entry.title | entry.link | published, 없으면 글 페이지 메타데이터 | 원문 페이지 trafilatura(robots 확인) | entry.summary | URL 해시 | - |
| `list_origin` | 목록 행 | 토픽 URL | 목록 time | 원문 링크 trafilatura | 목록 요약 앞부분(소스 요약) | `topic:<id>` | points, comments |
| `arxiv` | item.title | `https://arxiv.org/abs/<id>` | 발표일(RSS pubDate, 미 동부 자정) | 초록(PDF 안 받음) | 없음 | `arxiv:<id>` | arxiv_id, categories, announce_type, authors |
| `hackernews` | hit.title | `https://news.ycombinator.com/item?id=<id>` | created_at_i | 원문 링크 trafilatura(자기 글은 story_text) | 없음 | `hn:<id>` | hn_id, points, comments |
| `github_releases` | `<repo> <릴리스 제목>` | 릴리스 페이지 | updated | 릴리스 노트 | 노트 앞 1,000자 | URL 해시 | - |
| `github_trending` | 레포 이름·설명(`repo_trending`) | 레포 | 실행 주차 | README 앞 3,000자(키워드 통과 레포만) | 설명 | - | - |
| `youtube_channel` | video title(`videos`) | watch?v= | published | 없음(전사는 video 단계) | 영상 설명 | video id | 길이, 자막, 챕터 |

원문 링크(`list_origin`, `hackernews`)는 `links.role='origin_candidate'`로 저장돼 URL 중복 연결(`filter/dedupe.py`)의 열쇠가 된다.
HN과 GeekNews가 같은 원문을 올리면 원본 쪽 하나만 요약된다(`filter.yaml origin_rank`, 둘 다 curation).

## 3. 새 유형의 양 제어와 이용 규칙

### `arxiv`
- 받는 곳: 공식 RSS `https://rss.arxiv.org/rss/<분류>+<분류>`(분류를 +로 묶음, 2,000건 상한, 하루 한 번 미 동부 자정 갱신, 주말 비어 있음).
  출처 https://info.arxiv.org/help/rss.html, 항목 형식 https://info.arxiv.org/help/rss_specifications.html (2026-11-30 확인)
- 이용 규칙: "make no more than one request every three seconds", "limit requests to a single connection at a time"
  (https://info.arxiv.org/help/api/tou.html, RSS·API 공통, 2026-11-30 확인). 코드가 arXiv 호스트 간격을 3초로 고정한다.
  메타데이터는 CC0, e-print(PDF 등) 저장·재배포는 금지라 초록만 쓴다. "arXiv가 보증한다"고 표시하지 않는다
- 양 제어: `announce_types`(기본 `new`, 교차 등록·개정판 제외), 발표일마다 키워드 점수(제목 3점·초록 1점, 통과 우선) 상위 `max_per_day`건.
  같은 날 이미 저장한 건수도 센다(재실행해도 상한을 넘지 않음)
- 발행 시각을 제출일이 아니라 발표일로 둔 이유: API의 제출일 기준으로 받으면 새벽 2시 nightly 범위(어제~오늘)에 아직 발표되지
  않은 논문만 해당해 거의 다 빠진다. RSS 발표일은 nightly 범위 안에 든다
- 백필 없음: RSS는 최근 발표일 하루만 담는다. 범위 시작이 그보다 앞서면 `covered=False`와 메모를 남긴다

### `hackernews`
- 받는 곳: 공식 검색 API `https://hn.algolia.com/api/v1/search_by_date?tags=story&numericFilters=created_at_i>=A,created_at_i<B,points>=N`
  (HN 공식 API 저장소 https://github.com/HackerNews/API 가 안내하는 검색. Firebase API는 "There is currently no rate limit"이지만 항목을
  하나씩 받아야 해서 쓰지 않음)
- 이용 규칙: 검색 API의 요청 한도는 공식 문서에서 확인하지 못했다(문서 페이지가 JS 전용, 제3자 글에 "시간당 10,000회" 언급만).
  하루 1~5회 요청이고 같은 도메인 1초 간격을 지킨다
- 양 제어: `min_points`(서버에서 거름), 게시일(한국 시간)마다 키워드 통과 우선·점수 높은 순 `max_per_day`건, 자기 글(Ask HN 등) 기본 제외
- nightly 범위가 이틀(어제~오늘)이라 오늘 글은 점수가 덜 쌓였을 때 문턱에 못 미쳐도 다음 날 다시 본다

## 4. 프로브 (`python -m trendsit.collect.probe <url> [--json]`)

규칙 순서: 주소 패턴 → 응답 형식(RSS/Atom) → HTML의 `<link rel="alternate" type="application/rss+xml|atom+xml">` → 흔한 피드 경로
(`/feed`, `/rss.xml`, `/feed.xml`, `/atom.xml`, `/index.xml`, `/rss`) 추정 → 거절.
`feed_full`과 `feed_link`는 최근 5건 중 피드 `content`가 1,500자 이상인 항목이 60% 이상이면 `feed_full`이다(NVIDIA·ZDNet처럼 300~1,200자 발췌만 주는 피드를 전문으로 오인하지 않게, 11/30 실측으로 정함).

| 결과 칸 | 뜻 |
|---|---|
| type, rule | 유형과 판별 근거 |
| registrable, reasons | 등록 가능 여부와 불가 이유(지원하지 않는 유형, robots 차단, 로그인·JS 필요, 확인 화면, 본문 추출 실패율, 중복) |
| warnings | 등록은 되지만 볼 것(30일 새 글 없음, 경로 추정으로 찾은 피드, 주말 빈 arXiv 피드 등) |
| items | 최근 최대 5건: 제목, 날짜, 본문 길이, 본문 유무, 본문 출처(feed, page, abstract, self_text, none), 키워드 통과 |
| est_per_day, per_day_basis | 소스가 내는 하루 건수(피드가 30일 이상 담으면 최근 30일 기준, 아니면 담긴 기간 평균) |
| est_per_day_capped | 유형별 문턱·상한·키워드 통과율 적용 뒤 하루 저장 예상 |
| keyword_pass_rate | 피드 전체(표본) 제목+요약의 키워드 통과 비율(관심사 13개, `keywords.yaml`) |
| duplicate_of | 이미 있는 소스 id(피드 주소나 호스트가 같음) |
| suggested | sources.yaml에 붙일 모양 |

- 보안: 모든 요청은 `Fetcher`(safe_fetch): http/https만, 사설·루프백·링크로컬 주소 차단(DNS로 풀어 검사, 연결 주소 고정), 리다이렉트마다 재검사
  최대 5회, 응답 5MB·읽기 15초 상한. 프로브 전체 90초·요청 25회 상한. 주소 패턴만으로 판별하는 유형도 먼저 SSRF 검사
- 예의: 같은 도메인 1초 1회(arXiv 3초), 글 페이지는 robots.txt. HTTP 캐시를 쓰지 않아 디스크에 쓰지 않는다. DB에 쓰지 않는다
- GeekNews(news.hada.io)는 요청 없이 거절(RSS·상세 페이지 금지 규칙, S1 Q1·Q5). 확인 화면(Cloudflare, Turnstile, reCAPTCHA)은 우회하지 않고 거절

### 반환 JSON 예시 (관리 화면 연결용)
`Prober.probe()`는 `ProbeResult` 데이터클래스를 돌려준다. `dataclasses.asdict(r)`가 아래 모양이고 CLI `--json`은 이것의 배열이다.
레인 A의 `POST /admin/api/sources/probe`(포트 8790)는 `{"url": "..."}`를 받아 이 객체 하나를 돌려주면 된다.
실측(2026-11-30, 항목 1건만 남김):

```json
{
 "input_url": "https://blog.modelcontextprotocol.io/",
 "type": "feed_link",
 "rule": "피드 자동 발견(<link rel=alternate>)",
 "registrable": true,
 "reasons": [],
 "warnings": [],
 "final_url": "https://blog.modelcontextprotocol.io/",
 "feed_url": "https://blog.modelcontextprotocol.io/index.xml",
 "language": "en",
 "items": [
  {
   "title": "Two Years of MCP Builders",
   "url": "https://blog.modelcontextprotocol.io/posts/mcp-turns-two/",
   "published": "2026-11-24T18:00+09:00",
   "body_chars": 10572,
   "has_body": true,
   "body_from": "page",
   "keyword_pass": true,
   "error": null
  }
 ],
 "feed_entries": 30,
 "recent_30d": 3,
 "est_per_day": 0.1,
 "est_per_day_capped": 0.1,
 "per_day_basis": "최근 30일 3건",
 "keyword_pass_rate": 1.0,
 "body_fail_rate": 0.0,
 "duplicate_of": null,
 "suggested": {
  "id": "modelcontextprotocol",
  "name": "Model Context Protocol Blog",
  "kind": "primary",
  "feed": "https://blog.modelcontextprotocol.io/index.xml",
  "fetch": "feed_summary",
  "backfill": {
   "method": "rss_only"
  }
 },
 "requests": 7,
 "elapsed_s": 10.3
}
```

- `type`은 1장의 유형 id 또는 `null`(판별 못 함). `registrable=false`면 `reasons`가 하나 이상
- `suggested`는 유형마다 모양이 다르다: 글 유형은 `text[]` 한 항목, `github_releases`는 `{"github.tracked": [...]}`,
  `youtube_channel`은 `{"video": {...}}`. 그대로 쓰지 말고 id·name·kind를 사람이 확인
- 날짜는 한국 시간 ISO(분까지). `items`는 최근 순 최대 5건

## 5. 알려진 한계
- `feed_full` 판정은 `content` 칸 기준이다. Atom `summary`에 전문을 넣는 피드(예: simonw)는 지금 수집기가 글 페이지를 다시 받으므로 프로브도
  `feed_link`로 낸다(수집기 동작과 맞춤). 요약 칸 전문을 본문으로 쓰려면 수집기 변경이 필요
- 피드 없는 웹페이지(목록 셀렉터 방식)는 지원하지 않는다. 112_research 조사대로 등록 때 LLM 1회로 셀렉터를 만드는 방식이 후속 후보
