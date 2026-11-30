# 관련성 평가셋 (기획 113 3~5장, 기준 `eval/criteria/relevance_v1.md`)

```
uv run python -m eval.relevance_sample      # 스냅숏 eval/snapshots/relevance_v1_dev/ + 목록 eval/labels/relevance_v1_dev.todo.csv
uv run python -m eval.label relevance       # 한 건씩 k/d + 이유 → eval/labels/relevance_v1.csv (q로 멈추고 다시 치면 이어 감)
uv run python -m eval.score_relevance       # 필터·글 카드 채점 → reports/eval/relevance_baseline_<날짜>.md
```

- 표본: 기본 2026-11-02~11-15(items.day), 120건, seed 45. 기간이 부족하면 멈춘다. 넓히기 `--from/--to`, 다시 뽑기 `--force`
- 라벨 키: `k` keep(키워드 번호, 공백으로 여러 개, 첫째가 주된 것) · `d` drop(tag 번호, 빈 줄은 건너뛰기) · 이유 한 줄(애매하면 끝에 `?`)
  · `u` 직전 되돌리기 · `s` 나중에 · `o` URL 열기 · `h` 기준 요약 · `q` 종료
- 화면에는 점수·필터 결정·글 카드 relevance·층이 나오지 않는다. 20건마다 `?` 비율, 20% 넘으면 기준 문서를 고친다
- 웹 라벨(주 수단, 아이폰 Safari 우선): `uv run python -m eval.label_web [--port 8789] [--labels …]` → http://127.0.0.1:8789/
  · 127.0.0.1에만 바인딩, 자체 인증 없음(밖에서 쓰려면 앞에 Cloudflare Access). CLI와 같은 `relevance_v1.csv`·같은 열에 쓰고, 고치면 그 줄을 바꾼다
  · 화면: 포함/제외 → 키워드(처음 고른 것이 주)·제외 유형 → 이유 한 줄(+ 애매함 `?`·본문 이상) → 저장하고 다음. 목록·기준·사용법 버튼
  · 저장 실패는 브라우저에 쌓아 두고 자동 재시도("저장 안 된 n건"). 시험할 때는 `--labels /tmp/x.csv`로 실제 라벨 파일을 건드리지 않는다
- 채점은 층화 표본이라 전체 수치와 랜덤 층만 수치를 따로 낸다. 판정 없음(unscored)·카드 없음은 drop으로 센다

## 표본 늘리기·test·묶기 쌍 (기획 120 3.1, B)
```
uv run python -m eval.relevance_sample -n 200 --extend     # dev 120 → 200. 기존 줄은 바이트 그대로, 추가분은 200건 기준 층 비율로 뒤에
uv run python -m eval.relevance_sample --from 2026-11-16 --to 2026-11-29 --name relevance_v1_test --seed 47 \
    --exclude-todo eval/labels/relevance_v1_dev.todo.csv    # test 120 + 스냅숏 relevance_v1_test
uv run python -m eval.pair_sample                          # 묶기 dev: W45~W46 150쌍, seed 45 → same_event_v1_dev
uv run python -m eval.pair_sample --weeks 2026-W47,2026-W48 -n 80 --name same_event_v1_test --seed 47
```
- 쌍 층(114 4.2를 %로): judge 0.65~0.80 30 · auto 0.80 이상 20 · below 0.50~0.65 20 · name(구체 이름 공유, 안 묶임) 15 ·
  cross(한↔영 또는 글↔영상·레포, 유사도 0.50 이상이거나 이름 공유) 10 · random 5. 문턱은 `config/brief.yaml` cluster.thresholds
- 유사도는 운영 묶기와 같은 벡터·계산(현재판 run의 구성원, 저장된 임베딩, `build_pairs`). run이 기록한 쌍은 그 sim.
  run 뒤 덮어쓴 레포·영상 벡터로만 계산되는 쌍은 뺀다. 임베딩을 새로 계산하지 않는다
- 제외: 레포끼리 쌍, `item_same_as`, 기준 문서 경계 사례 쌍. 한 구성원은 최대 `--cap 4`쌍. 층이 모자라면 멈춘다(`--spill`이면 인접 층으로)
- 스냅숏 `pairs.jsonl`에만 `sim`·`cluster_same_v0`·`decide_v0`(판정 안 한 쌍은 null)·`route_v0`. todo에는 없다

## 모델 라벨 확인 화면 (기획 120 3.4, `eval/label_web.py`)

```
uv run python -m eval.label_web [--port 8789] [--data eval] [--labels …] [--pair-labels …]
```

- 홈 = 묶음 목록: (관련성 / 묶기) × (dev / test) × (갈린 것 확인 `adjudicate` / 가린 채 확인 `audit`) + 관련성 dev 처음부터 직접 라벨.
  묶음마다 남은 수/전체. 합의 CSV(`<mode>_v1_<split>.consensus.csv`)나 스냅숏이 없으면 "준비 중"
- 파일은 요청 때마다 있는지 보고, 바뀌었으면 다시 읽는다. 합의·todo·스냅숏이 새로 생겨도 서버를 다시 띄우지 않는다
- 갈린 것 확인: 글(또는 글 쌍) 아래 세 모델 답(판정·키워드 또는 유형·이유)을 판정별로 묶어 보인다. 카드를 누르면 그 답이 채워지고 "저장하고 다음"(두 번 누르면 끝). 고치거나 직접 입력도 된다. 이유 필수
- 가린 채 확인: 모델 답은 화면·API 응답 어디에도 없다(저장 뒤에도). 이유는 선택
- 어느 묶음도 점수·필터 결정·카드 relevance·유사도·판정기 답·층·합의 표(votes 등)를 응답에 넣지 않는다(`tests/test_label_web.py`)
- 기록: 관련성은 `relevance_v1.csv`(CLI와 같은 파일, 끝 열 `review_kind` = adjudicate/audit/빈칸). 옛 파일은 첫 저장 때 열을 붙이고 기존 줄은 빈칸.
  묶기는 `same_event_v1.csv`(`pair_id,week,a,b,label,why,tags,labeler,criteria,labeled_at,split,review_kind`).
  한 (글, split)에 사람 줄 하나: 이미 직접 단 글은 확인 묶음에서 끝난 것으로 세고, 고치면 그 줄을 바꾼다.
  모델 답을 본 라벨(adjudicate)은 다른 묶음에서 고쳐도 adjudicate로 남는다
- 시험: `--data /tmp/x`(그 안에 `labels/`·`snapshots/`, 환경 변수 `LABEL_WEB_DATA`도 된다)로 실제 라벨 파일을 건드리지 않는다

## 판정 방식 재생 벤치 (기획 121 R, `eval/relevance_bench.py`)

```
uv run python -m eval.relevance_bench --gold ~/Claude/projects/trendsit/eval/labels/relevance_v1_dev.gold.csv --llm claude,qwen
uv run python -m eval.relevance_bench_local        # 로컬 추론(리랭커)만 채움. 00:00~01:40·02:50~07:00에만, 이어 하기
uv run python -m eval.relevance_prod_check --gold <gold.csv>     # 권고 구성을 운영 코드 그대로(run_filter + relevance_judge, qwen)
uv run python -m eval.keyword_expand --run 1       # 이름만 → 정의·별칭 자동 확장(Claude, 추가 질문 b)
```
- 데이터는 `TRENDSIT_EVAL_DATA`(또는 `--data`)의 snapshots·labels·criteria를 읽기만 한다. 캐시 `/tmp/trendsit_relevance_bench`(임베딩·리랭커·LLM 답)
- 벤치는 기본으로 로컬 추론을 새로 하지 않는다(캐시에 없으면 "자정 뒤 실행 대기"). OpenRouter 지출은 공용 장부 `~/.config/trendsit/bench_spend.json`(policy 따라 키 선택)
- 결과: `reports/eval/relevance_bench_<날짜>.md`
