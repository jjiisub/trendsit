# 추가 소스 후보 조사 (2026-11-30, 레인 S)

- 방법: 후보 주소를 `python -m trendsit.collect.probe --json`으로 실제 접속해 판별했다(규칙만, LLM 없음, DB 쓰기 없음). 1차 44개, 2차 10개, 3차 1개, 겹치는 것을 빼면 서로 다른 소스 50개
- 원자료: 실행 당시 `/tmp/srcprobe/round1.json`, `round2.json`, `round3.json`(임시 파일, 커밋 안 함). 다시 돌리려면 `/tmp/srcprobe/urls.txt`, `urls2.txt`
- 하루 예상: 피드가 30일 이상 담으면 최근 30일 건수 ÷ 30, 아니면 피드가 담은 기간의 평균. 키워드 통과율은 피드 전체의 제목+요약을 `keywords.yaml`(관심사 13개)에 대어 본 비율
- 키워드 통과율은 실제 필터 통과율의 대용값이다. 지금 소스의 실측(10/31~11/29)은 AI타임스 키워드 통과 85% · 임베딩 keep 84%, GeekNews 69% · 66%로 거의 같다
- 프로브 중 판별 규칙 하나를 고쳤다. 1차에서 NVIDIA(약 390자)와 ZDNet Korea(약 900~1,200자)의 발췌 피드가 `feed_full`로 나와, 전문 판정 문턱을 300자에서 1,500자로 올리고 두 곳을 다시 돌렸다(2차에서 `feed_link`, 본문 실패 0%). 1차의 다른 `feed_full` 결과는 새 문턱에서도 그대로다(최근 5건 중 4건 이상이 1,500자 이상)

## 1. 지금 수집량 (기준)

DB 읽기 전용, 게시일 10/31~11/29(30일).

| 소스 | 종류 | 30일 건수 | 하루 | 비중 |
|---|---|---|---|---|
| aitimes | news | 927 | 30.9 | 50% |
| geeknews | curation | 497 | 16.6 | 27% |
| github_releases | release | 199 | 6.6 | 11% |
| openai | primary | 85 | 2.8 | 5% |
| simonw | curation(blog) | 74 | 2.5 | 4% |
| techbridge | video | 62 | 2.1 | 3% |
| deepmind | primary | 10 | 0.3 | 0.5% |
| anthropic | primary | 4 | 0.1 | 0.2% |
| 합계 | | 1,858 | 61.9 | |

- 1차 소스(연구소·기업 공식)가 하루 3.3건(5%)뿐이다. AI타임스 한 곳이 절반이다
- 11월 `item_card` 비용은 1,124회 $2.448, 건당 $0.0022이다(steps 표)

## 2. 전체 프로브 표

O = 등록 가능, X = 등록 불가. 본문 열의 "피드"는 피드에 전문이 있음, "링크"는 원문 페이지에서 추출한 결과.

| # | 소스 | 주소(피드) | 유형 | 언어 | 하루 | 30일 | 키워드 통과 | 본문 | 판정 | 메모 |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | arXiv cs.CL·AI·LG | rss.arxiv.org/rss/cs.CL+cs.AI+cs.LG | arxiv | en | 277.6(7일 제출, 교차 포함) | - | 73% | 초록 957~1,606자 | O | 주말이라 RSS가 비어 공식 API로 셈. 상한 10이면 하루 약 7 |
| 2 | Hacker News | hn.algolia.com search_by_date | hackernews | en | 30.1(150점 이상) | - | 18% | 링크 5/5 | O | 상한 적용하면 하루 약 5.4 |
| 3 | Hugging Face Blog | huggingface.co/blog/feed.xml | feed_link | en | 0.93 | 28 | 41% | 링크 5/5 | O | |
| 4 | HF Daily Papers | huggingface.co/papers | - | - | - | - | - | - | X | 피드 없음. 4장 참고 |
| 5 | HF Daily Papers API | huggingface.co/api/daily_papers | - | - | 약 60 | - | - | - | X | JSON이라 지원 유형 밖. 4장 참고 |
| 6 | Meta AI Blog | ai.meta.com/blog | - | - | - | - | - | - | X | 피드 없는 웹페이지 |
| 7 | Mistral AI News | mistral.ai/news/rss | feed_link | en | 0.03 | 1 | 46% | 링크 5/5 | O | 드물지만 모델 출시 1차 |
| 8 | Google Keyword AI | blog.google/innovation-and-ai/technology/ai/rss/ | feed_link | en | 0.53 | 16 | 70% | 링크 5/5(520~5,214자) | O | 경로 추정으로 찾음 |
| 9 | Google Research | research.google/blog/rss/ | feed_link | en | 0.30 | 9 | 52% | 링크 5/5 | O | 경로 추정 |
| 10 | Microsoft Research | microsoft.com/en-us/research/feed/ | feed_full | en | 0.20 | 6 | 90% | 피드 5/5 | O | |
| 11 | Qwen Blog | qwenlm.github.io/blog/index.xml | feed_link | en | 0 | 0 | 93% | 링크 5/5 | O(보류) | 마지막 글 2025-09-22. 활동 없음 |
| 12 | Google Developers Blog | developers.googleblog.com/feed/ | feed_link | en | ? | ? | 90% | 링크 5/5 | O(보류) | 항목에 날짜가 없어 하루 건수 추정 불가 |
| 13 | NVIDIA Technical Blog | developer.nvidia.com/blog/feed | feed_link | en | 1.43 | 43 | 93% | 링크 5/5 | O(보류) | 제품·튜토리얼 비중 큼 |
| 14 | AWS ML Blog | aws.amazon.com/blogs/machine-learning/feed/ | feed_full | en | 1.93 | 20 | 85% | 피드 5/5 | O(보류) | 고객 사례·사용법 위주(관심 밖 설명과 같은 성격) |
| 15 | Ollama Blog | ollama.com/blog/rss.xml | feed_link | en | 0.03 | 1 | 94% | 링크 5/5 | O | |
| 16 | llama.cpp 릴리스 | github.com/ggml-org/llama.cpp/releases.atom | github_releases | en | 10.0 | 10 | - | 노트 | O(비추천) | 빌드마다 릴리스, 하루 10건 이상(피드 10건이 하루 안) |
| 17 | vLLM 릴리스 | github.com/vllm-project/vllm/releases.atom | github_releases | en | 0.3 | 9 | - | 노트 | O | |
| 18 | r/LocalLLaMA top | reddit.com/r/LocalLLaMA/top/.rss?t=day | - | - | - | - | - | - | X | HTTP 404(비로그인 요청 거부) |
| 19 | r/LocalLLaMA | reddit.com/r/LocalLLaMA/.rss | - | - | - | - | - | - | X | HTTP 404 |
| 20 | LM Studio Blog | lmstudio.ai/rss.xml | feed_link | en | 0.03 | 1 | 56% | 링크 5/5 | O(보류) | 경로 추정 |
| 21 | gemini-cli 릴리스 | github.com/google-gemini/gemini-cli/releases.atom | github_releases | en | 0.97 | 10 | - | 노트(89~555자) | O(보류) | preview·nightly가 섞임 |
| 22 | Cursor Changelog | cursor.com/changelog/rss.xml | feed_full | en | 0.07 | 2 | 90% | 피드 5/5 | O | 경로 추정 |
| 23 | MCP Blog | blog.modelcontextprotocol.io/index.xml | feed_link | en | 0.10 | 3 | 100% | 링크 5/5 | O | |
| 24 | LangChain Blog | langchain.com/blog/rss.xml | feed_link | en | 1.20 | 36 | 93% | 링크 5/5 | O | 경로 추정 |
| 25 | GitHub Blog | github.blog/feed/ | feed_full | en | 0.43 | 10 | 60% | 피드 5/5 | O(보류) | /ai-and-ml/만 따로 받지 못하고 블로그 전체 피드 |
| 26 | Epoch AI | epoch.ai/atom.xml | feed_link | en | 0.27 | 8 | 96% | 링크 5/5 | O | |
| 27 | METR | metr.org/feed.xml | feed_full | en | 0.17 | 5 | 97% | 피드 5/5 | O | 한 건이 최대 18만 자 |
| 28 | LMArena News | news.lmarena.ai | - | - | - | - | - | - | X | 피드 없는 웹페이지 |
| 29 | Embrace The Red | embracethered.com/blog/index.xml | feed_link | en | 0 | 0 | 63% | 링크 5/5 | O(보류) | 마지막 글 2026-10-13 |
| 30 | Latent Space | latent.space/feeds/all.xml | feed_full | en | 1.18 | 20 | 65% | 피드 5/5 | O | 팟캐스트 전사 포함(최대 9.7만 자) |
| 31 | AINews | news.smol.ai → latent.space/feeds/all.xml | feed_full | en | 1.18 | 20 | 65% | 피드 | X(중복) | 자동 발견이 Latent Space 피드로 이어짐. 30번과 같은 소스 |
| 32 | AINews(옛 주소) | buttondown.com/ainews | - | - | - | - | - | - | X | hCaptcha 확인 화면(우회하지 않음) |
| 33 | AINews(옛 RSS) | buttondown.com/ainews/rss | feed_link | en | 0 | 0 | 100% | 링크 4/5 | O(사용 안 함) | 2025-04에 멈춤(제목 "MOVED TO news.smol.ai") |
| 34 | Interconnects | interconnects.ai/feed | feed_full | en | 0.07 | 2 | 55% | 피드 5/5 | O(보류) | 한 달 2건 |
| 35 | Import AI | jack-clark.net/feed/ | feed_full | en | 0.13 | 4 | 100% | 피드 5/5 | O | |
| 36 | The Pragmatic Engineer | newsletter.pragmaticengineer.com/feed | feed_full | en | 0.37 | 11 | 95% | 피드 4/5(1건 394자) | O | 유료 글은 앞부분만 |
| 37 | Ahead of AI (Raschka) | magazine.sebastianraschka.com/feed | feed_full | en | 0.03 | 1 | 95% | 피드 5/5 | O(보류) | 한 달 1건 |
| 38 | Lil'Log | lilianweng.github.io/index.xml | feed_link | en | 0 | 0 | 43% | 링크 5/5 | O(보류) | 마지막 글 2026-07-04 |
| 39 | Together AI Blog | together.ai/blog/rss.xml | feed_link | en | 0.43 | 13 | 87% | 링크 5/5 | O(보류) | 업체 블로그, 제품 홍보 비중 |
| 40 | vLLM Blog | vllm.ai/blog/rss.xml | feed_link | en | 0.50 | 15 | 66% | 링크 5/5 | O | |
| 41 | Anthropic Engineering | anthropic.com/engineering | - | - | - | - | - | - | X | 피드 없음. anthropic 소스와 호스트도 겹침 |
| 42 | Simon Willison | simonwillison.net/atom/everything/ | feed_link | en | 2.61 | 30 | 83% | 링크 5/5 | X(중복) | 이미 simonw |
| 43 | 카카오 기술 블로그 | tech.kakao.com/blog/feed | feed_link | ko | 0.20 | 6 | 50% | 링크 0/5(160~231자) | X | 본문 추출 실패율 100%(JS 화면) |
| 44 | 네이버 D2(홈) | d2.naver.com/home | - | - | - | - | - | - | X | 홈이 JS 화면이라 피드 링크를 못 찾음 |
| 45 | 네이버 D2(피드) | d2.naver.com/d2.atom | feed_full | ko | 1.45 | 20 | 100% | 피드 5/5 | O | 피드 주소를 직접 넣으면 됨 |
| 46 | 우아한형제들 | techblog.woowahan.com/feed/ | feed_full | ko | 0.30 | 9 | 50% | 피드 5/5 | O(보류) | 일반 개발 글 비중 |
| 47 | 토스 테크 | toss.tech/rss.xml | feed_full | ko | 0.27 | 8 | 30% | 피드 5/5 | O(보류) | 키워드 통과 30% |
| 48 | ITWorld Korea | itworld.co.kr/feed/ | feed_link | ko | 2.82 | 20 | 75% | 링크 5/5 | O | |
| 49 | LY Corp 기술 블로그(한국어) | techblog.lycorp.co.jp/ko/feed/index.xml | feed_link | ko | 0.13 | 4 | 76% | 링크 5/5 | O(보류) | |
| 50 | 바이라인네트워크 | byline.network/feed/ | feed_link | ko | 4.14 | 20 | 70% | 링크 5/5 | O(보류) | 언론. 경로 추정 |
| 51 | 블로터 | cdn.bloter.net/rss/gns_allArticle.xml | feed_link | ko | 23.18 | 50 | 52% | 링크 5/5 | O(비추천) | 하루 23건, AI타임스처럼 한 곳이 양을 지배 |
| 52 | ZDNet Korea | zdnet.co.kr/feed/ | feed_link | ko | 30.0 | 30 | 57% | 링크 5/5(703~1,403자) | O(비추천) | 하루 30건, 짧은 기사 |
| 53 | GeekNews | news.hada.io | list_origin | ko | - | - | - | - | X(중복) | 이미 geeknews. RSS·상세 페이지 금지 규칙이라 요청하지 않음 |

## 3. 추천 20개

선정 기준(판단):
- 관심사(에이전트·코딩 도구·MCP·오픈웨이트·평가·보안)에 맞는 **1차 소스**를 먼저 넣는다. 지금은 1차가 5%다
- 키워드 통과율 50% 이상을 우선한다
- 한 곳이 하루 3건을 넘으면 넣지 않는다(arXiv·HN은 상한으로 묶음)
- 최근 30일에 글이 있어야 한다

| # | 소스 | 유형(fetch) | 하루 예상(상한 뒤) | 본문 | 필터 통과 추정 | 왜 이 소스인가 | 위험 |
|---|---|---|---|---|---|---|---|
| 1 | arXiv cs.CL·cs.AI·cs.LG | arxiv(상한 10, new만) | 약 7.1(주 5일 × 10) | 초록 약 1~1.6천 자 | 85% 이상 | 사용자 요청. 평가·추론·에이전트 연구의 1차 출처, deep_text의 arxiv 도구와 이어짐 | 원 공급이 하루 수백 건이라 상한이 키워드 점수로 자름(질이 아니라 단어 수). 초록뿐이라 카드가 얕음 |
| 2 | Hacker News | hackernews(150점, 상한 8) | 약 5.4 | 원문 링크 추출 5/5 | 상한 안은 키워드 통과 글이 먼저라 높음(원 공급의 18%) | 사용자 요청. 영어권 개발자 반응. GeekNews와 원문이 겹치면 URL 중복 연결로 하나만 요약 | 원문 사이트가 제각각이라 추출 실패가 생김. 검색 API의 공식 한도 미확인 |
| 3 | Hugging Face Blog | feed_title | 0.93 | 링크 5/5 | 41% | 오픈웨이트 모델·라이브러리 1차 | 튜토리얼 비중 |
| 4 | Google Research | feed_summary | 0.30 | 링크 5/5 | 52% | 연구 1차(DeepMind와 다른 축) | 과학 일반 글 섞임 |
| 5 | Google Keyword AI | feed_summary | 0.53 | 링크 5/5 | 70% | Gemini 제품 발표 1차 | DeepMind 블로그와 같은 발표가 겹칠 수 있음(URL이 달라 중복 연결이 안 됨, 묶기 몫) |
| 6 | Microsoft Research | feed_full | 0.20 | 피드 전문 | 90% | 연구 1차, 피드에 전문 | 일부 글이 매우 김(요약은 앞 6,000자) |
| 7 | Mistral AI News | feed_summary | 0.03 | 링크 5/5 | 46% | 유럽 오픈웨이트 모델 출시 1차 | 거의 없음 |
| 8 | Ollama Blog | feed_summary | 0.03 | 링크 5/5 | 94% | 로컬 LLM 실행 1차(이미 ollama 릴리스 추적) | 릴리스와 겹침 |
| 9 | vLLM Blog | feed_summary | 0.50 | 링크 5/5 | 66% | 추론 서버·로컬 서빙 1차 | |
| 10 | vLLM 릴리스 | github.tracked | 0.30 | 릴리스 노트 | 높음(릴리스는 키워드 판정 그대로) | 로컬 서빙 실행 환경 변화 | 노트가 아주 긴 릴리스 있음(5.9만 자) |
| 11 | LangChain Blog | feed_summary | 1.20 | 링크 5/5 | 93% | 에이전트 프레임워크·평가 실무 | 자사 제품 홍보 섞임 |
| 12 | MCP Blog | feed_summary | 0.10 | 링크 5/5 | 100% | MCP 사양 변경 1차(관심사 mcp-tools) | |
| 13 | Cursor Changelog | feed_full | 0.07 | 피드 전문 | 90% | 코딩 에이전트 도구 변경 기록(관심사 coding-agent) | |
| 14 | Epoch AI | feed_summary | 0.27 | 링크 5/5 | 96% | 벤치마크·연산량 추세(관심사 eval, ai-industry) | |
| 15 | METR | feed_full | 0.17 | 피드 전문 | 97% | 에이전트 능력 평가·안전 1차 | 한 건이 매우 김 |
| 16 | Latent Space(AINews 포함) | feed_full | 1.18 | 피드 전문 | 65% | AI 엔지니어링 큐레이션(AINews 일간 요약이 이 피드로 이어짐) | 팟캐스트 전사가 김. 2차 소스라 원문 추적 부담 |
| 17 | Import AI | feed_full | 0.13 | 피드 전문 | 100% | 연구 동향 주간 큐레이션 | |
| 18 | The Pragmatic Engineer | feed_full | 0.37 | 피드 전문(유료는 앞부분) | 95% | 개발 실무·AI 도구 도입 경험(관심사 dev-practice) | 유료 글은 짧음 |
| 19 | 네이버 D2 | feed_full(d2.atom) | 1.45(피드가 담은 기간 평균) | 피드 전문 | 100% | 한국어 기술 1차. 한국어 비중이 AI타임스·GeekNews에 쏠린 것을 나눔 | 30일 기준이 아니라 과대 추정일 수 있음 |
| 20 | ITWorld Korea | feed_summary | 2.82 | 링크 5/5 | 75% | 한국어 IT 매체(AI타임스 외 두 번째 언론) | 번역 기사 비중, 언론이라 1차 아님 |

하루 합계: 새 유형 약 12.5건(arXiv 7.1 + HN 5.4) + 나머지 18개 약 10.6건 = **약 23건**.

보류(등록은 되지만 지금은 넣지 않음): NVIDIA·AWS ML·Together(업체 튜토리얼·사례 비중), gemini-cli 릴리스(preview·nightly), GitHub Blog(블로그 전체 피드), 우아한형제들·토스·LY(키워드 통과 30~76%, 일반 개발 글), 바이라인(언론, 하루 4건), Interconnects·Raschka·LM Studio(월 1~2건), Qwen·Lil'Log·Embrace The Red(최근 30일 글 없음), Google Developers(날짜 없음).

비추천: 블로터(하루 23건), ZDNet Korea(하루 30건), llama.cpp 릴리스(하루 10건 이상). 한 곳이 양을 지배하는 문제를 키운다.

## 4. 추천 신호가 있는 대안: HF Daily Papers

- `huggingface.co/papers`: 피드가 없어 거절(규칙 판별). `huggingface.co/api/daily_papers`: JSON이라 지금 유형 목록 밖이라 거절
- 직접 확인한 것(11/30):
  - robots.txt는 `Allow: /`다
  - `?date=2026-11-26&limit=100`이 그날 논문 60건을 준다. 칸은 arXiv id, 제목, 초록(`summary`), `upvotes`, `numComments`, `publishedAt`
  - upvotes 상위는 87, 83, 76, 60, 49, …이고 20 이상이 12건이다
- **결론: 지금 유형으로는 등록 불가.** 대신 arXiv 원본보다 나은 순위 신호(사람 추천)가 있어, 작은 새 유형 `hf_daily_papers`(날짜별 JSON 1요청, `min_upvotes`·`max_per_day`)로 넣을 만하다. HN 수집기와 같은 구조라 코드 약 60줄로 추정한다
- arXiv를 켠다면 순위를 키워드 점수 대신 HF upvotes로 매기는 방식도 후보다(같은 arXiv id로 이어짐)
- 확인 못 한 것: 이 API가 HF의 공식 문서에 있는 공개 API인지, 요청 한도. 이번에 구현하지 않았다(닫힌 목록 밖, 메인 판단 필요)

## 5. 등록 불가와 이유

| 소스 | 이유 |
|---|---|
| HF Daily Papers(페이지, API) | 피드 없음 / JSON(지원 유형 밖). 4장 |
| Meta AI Blog, LMArena News, Anthropic Engineering, 네이버 D2 홈 | 피드 없는 웹페이지(목록 셀렉터 방식 미지원). D2는 피드 주소를 직접 넣으면 됨 |
| r/LocalLLaMA(두 주소) | HTTP 404(비로그인 요청 거부). 로그인·API 키 우회는 하지 않음 |
| buttondown.com/ainews | hCaptcha 확인 화면(우회하지 않음). 새 주소는 Latent Space와 같은 피드 |
| 카카오 기술 블로그 | 글 페이지가 JS 화면이라 본문 추출 실패 5/5(160~231자) |
| Simon Willison, GeekNews, news.smol.ai | 이미 있는 소스와 중복(news.smol.ai는 추천 16번과 같음) |

## 6. 구성 비율 제안

하루 건수(게시일 기준). "추천 20 추가"는 지금 설정에 3장을 그대로 더한 것이고, "제안"은 AI타임스를 하루 15건으로 묶은 경우다.

| 묶음 | 지금 | 추천 20 추가 | 제안(AI타임스 15/일) |
|---|---|---|---|
| 1차(연구소·기업·도구 공식) | 3.3(5%) | 3.3 + 5.8 = 9.1(11%) | 9.1(13%) |
| 연구(arXiv) | 0 | 7.1(8%) | 7.1(10%) |
| 큐레이션(GeekNews·HN·simonw·뉴스레터) | 19.1(31%) | 19.1 + 7.1 = 26.2(31%) | 26.2(38%) |
| 언론(AI타임스·ITWorld) | 30.9(50%) | 33.7(40%) | 17.8(26%) |
| 릴리스 | 6.6(11%) | 6.9(8%) | 6.9(10%) |
| 영상 | 2.1(3%) | 2.1(2%) | 2.1(3%) |
| 합계 | 61.9 | 약 85 | 약 70 |

- 추천만 더해도 AI타임스 비중은 50%에서 36%로 내려간다(30.9/85)
- 한 소스가 하루 건수의 25%를 넘지 않게 하려면 AI타임스에 하루 상한이 필요하다. 지금은 피드 유형에 `max_per_day`가 없어, 6장 제안은 수집기 변경(피드 유형에도 하루 상한, 키워드 점수 순) 뒤에야 가능하다(7장)
- 등록 순서 제안: (1) 1차 소스 13개와 vLLM 릴리스(하루 약 6건, 필터 부담 작음) → (2) HN(상한 8) → (3) arXiv(상한 10, 또는 HF upvotes 순위로 바꾼 뒤) → (4) 큐레이션 뉴스레터·한국어. 단계마다 일주일 실행 기록에서 소스별 필터 통과율과 item_card relevance를 보고 다음으로 간다

## 7. 하루 수집량·비용 영향 추정

| 항목 | 지금 | 추천 20 추가 | 근거 |
|---|---|---|---|
| 하루 수집 | 61.9건 | 약 85건(+23, +37%) | 1장, 3장 |
| 필터 통과(요약 대상) | 약 47건(76%) | 약 65건(+18) | 새 소스 키워드 통과율 가중 평균 약 78%(HN·arXiv는 상한 안이 대부분 통과), 지금 소스 실측 76% |
| item_card 비용 | 약 $0.10/일 | 약 +$0.04/일(주 약 +$0.28) | 건당 $0.0022(11월 실측) × 18 |
| deep_text·video·repo | 변화 거의 없음 | | 편집장 계획이 날마다 최대 5건, 영상 90분으로 묶임(후보만 늘어 선택 압력이 커짐) |
| 수집 요청 | | +약 35회/일 | 피드 18 + 원문 페이지 약 12 + HN 1~5 + arXiv 1(3초 간격) |
| 수집 시간 | | +약 1분 | 같은 도메인 1초, arXiv 3초 |
| weekly 묶기·선별 입력 | | 약 +37% | 묶기 decide 상한(주 60회)에 더 빨리 닿을 수 있음 |

- 돈으로는 작다(주 30센트 안팎, 주당 상한 $1.50 안). 부담은 필터 정밀도다. 필터 통과 77%(119 9.2)인 지금 판정으로는 소스를 늘리는 만큼 관심 밖 요약도 같이 는다. 그래서 등록은 관련성 판정 고도화(레인 R) 뒤에 하는 것이 맞다
- arXiv 초록은 300~1,600자라 "짧은 본문 92% 통과, 카드 high 7%"(119 9.2) 문제에 해당할 수 있다

## 8. 따로 고칠 것 (이번에 고치지 않음)

1. **simonw 피드의 전문을 쓰지 않는다.** `simonwillison.net/atom/everything/`는 전문을 Atom `summary`(type="html")에 담는데, 수집기의 `feed_full`(`text.py` `_body`)은 `content_html`만 본문으로 쓴다. 그래서 simonw는 `fetch: feed_full`인데도 매번 글 페이지를 다시 받는다(요청이 늘고, 추출 결과가 피드 전문과 다를 수 있음). 프로브는 수집기 동작에 맞춰 `feed_link`로 내고, 요약 칸이 1,500자 이상인 비율이 높으면 경고를 낸다(simonw는 짧은 링크 글이 많아 이번엔 경고가 나오지 않음)
2. **`collect/report.py`가 꺼진 소스를 0건 행으로 보여 준다.** `sources.text`를 그대로 돌기 때문이다. `enabled: false` 소스를 운영 설정에 넣으면 수집 리포트에 빈 행이 생긴다
3. **AI타임스 하루 상한.** 피드 유형에도 `max_per_day`(키워드 점수 순)를 두어야 6장 비율이 가능하다
4. **피드 없는 1차 소스.** Meta AI, Anthropic Engineering, LMArena는 피드가 없다. 112_research 조사대로 "등록 때 LLM 1회로 목록 셀렉터 생성 + 사람 확인" 유형이 생기면 들어올 수 있다
5. (환경) **`eval/criteria/` 미커밋.** 메인 작업 폴더에만 있어 레인 worktree에서 `tests/test_llm_label.py` 12개가 FileNotFoundError로 실패한다. 이번 변경과 무관하고, 폴더를 연결하면 23개가 모두 통과한다

## 9. 확인하지 못한 것

- 평일 arXiv RSS 실제 응답: 오늘(월) 오전에는 주말 피드라 비어 있었다. 수집기 테스트 픽스처는 공식 명세의 항목 예시로 합성했고, 하루 건수는 공식 API의 7일 제출 수(교차 등록 포함)로 셌다
- Algolia HN 검색 API의 공식 요청 한도(문서 페이지가 JS 전용). HF daily_papers API의 공식 지위와 한도
- 키워드 통과율과 실제 임베딩 필터·item_card relevance의 관계(새 소스에서는 아직 없음)
- Reddit은 404만 확인했다. 공식 API(OAuth)는 시도하지 않았다(키·로그인 필요)
