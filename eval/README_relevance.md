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
