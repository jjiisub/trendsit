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
- 채점은 층화 표본이라 전체 수치와 랜덤 층만 수치를 따로 낸다. 판정 없음(unscored)·카드 없음은 drop으로 센다
