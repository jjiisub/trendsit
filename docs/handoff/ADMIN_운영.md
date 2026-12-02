# ADMIN 운영: 관리 서버를 실서비스에 붙이는 순서

> 2026-11-30, 레인 A 1단계 구현(`final-admin`). **2026-12-01 B단계(`final-admin2`)**: 화면 6개(`trendsit/admin/ui/`), 알림 장착(`/admin/push`), 실행 기록 이전(`site_admin/runs`), 토픽 수·정렬·알림 덮어쓰기. 바뀐 순서는 2장, 새 API는 5장 끝. 설계는 `ADMIN_설계.md`. 이 문서의 명령은 **메인이 사용자 승인 뒤에** 실행한다(레인은 실행하지 않았다).
> 저장소가 공개라서 메일 주소, Cloudflare 계정·팀 이름·앱 id·AUD 값은 적지 않는다. 실제 값은 홈서버 문서(`~/Claude/projects/infra/README.md`)와 `~/.config/trendsit/admin_access.json`에만 둔다.

## 0. 무엇이 생겼나

| 구성 | 위치 |
|---|---|
| 관리 서버 | `python -m trendsit admin serve --port 8790`(`trendsit/admin/`), `127.0.0.1`만 바인딩, 경로는 `/admin/` 아래만 |
| 사용자 설정 | `data/admin/keywords.yaml`(사람 칸), `data/admin/sources.yaml`, `data/admin/keywords_managed.yaml`(시스템 칸, 자동 확장기가 쓸 자리), `data/admin/history/`(바꾸기 전 내용, 최근 50개) |
| 설정 병합 | `trendsit/core/overlay.py`. `config.load()`가 기본값 위에 얹는다. 파일이 없으면 지금과 완전히 같다 |
| nightly 기록 | `runs.summary_json.config_overlay = {hash, files, errors}`(덮어쓰기가 있을 때만). 오류가 있으면 attention 걸음 |
| 의존성 | 선택 묶음 `admin = ["pyjwt[crypto]"]`. 실행 폴더에서 `uv sync --extra admin`(다른 묶음과 함께 쓰는 중이면 `--extra embed --extra video --extra admin`) |

## 1. 환경 변수

| 이름 | 뜻 | 기본 |
|---|---|---|
| `TRENDSIT_ADMIN_ACCESS_TEAM` | Access 팀 도메인(`<팀>.cloudflareaccess.com`). JWT `iss`와 공개 키 주소 | 없으면 `~/.config/trendsit/admin_access.json`의 `team_domain` |
| `TRENDSIT_ADMIN_ACCESS_AUD` | `/admin` 경로 앱의 AUD 태그 | 없으면 같은 파일의 `aud` |
| `TRENDSIT_ADMIN_ORIGIN` | 쓰기 요청에 허용하는 Origin | `https://trendsit.jiseop.com` |
| `TRENDSIT_ADMIN_DIR` | 사용자 설정 폴더 | `<저장소>/data/admin` |
| `TRENDSIT_ADMIN_OVERLAY` | `0`이면 `config.load()`가 덮어쓰기를 얹지 않음(문제 생겼을 때 즉시 끄기, 평가 재현) | 켜짐 |
| `TRENDSIT_ADMIN_RUNS_DIR` | 실행 기록 상세 쪽(`/admin/runs/…`)을 낼 폴더. `site_src/build.py`가 `site` 옆 `site_admin/runs`에 만든다 | `<저장소>/site_admin/runs` |
| `TRENDSIT_PUSH_DIR` | 알림 키·등록 기기 폴더(`push keygen`이 만든 VAPID 키, `push_subscriptions.json`) | `~/.config/trendsit` |
| `TRENDSIT_ADMIN_INSECURE_NO_ACCESS` | `1`이면 JWT 검증을 끈다. **로컬 개발 전용**, 시작 로그에 큰 경고, `http://127.0.0.1:<포트>` Origin 허용, 쿠키에 Secure 없음 | 꺼짐 |

Access 설정이 없고 검증 끄기도 없으면 서버는 **시작을 거부**한다(헤더 없는 요청이 열려 있는 상태가 생기지 않게). `admin_access.json` 모양: `{"team_domain": "<팀>.cloudflareaccess.com", "aud": "<AUD 태그>"}`, 권한 600.

## 2. 붙이는 순서 (순서가 중요: Access → 서버 → 터널)

1. **Access 경로 앱 두 개**(홈서버 문서 "새 앱 붙이는 절차" 1)과 같고 `domain`만 경로 포함)
   - `trendsit.jiseop.com/admin`: self-hosted, 기존 앱과 같은 정책(본인 메일만, One-time PIN). AUD 태그와 팀 도메인을 `~/.config/trendsit/admin_access.json`(권한 600)에
   - `trendsit.jiseop.com/admin/push/claim`: **Bypass**(정책 Bypass, Everyone). 홈 화면 앱의 코드 등록 화면만. 범위는 이 경로 아래뿐이고 관리 서버도 이 경로만 JWT 없이 받는다(그 밖의 `/admin/push/*`는 JWT 필요). 코드가 없으면 404, 코드는 10분·1회·틀린 입력 5번이면 소멸(PUSH_설계 4장)
2. **확인(터널 규칙 전)**: 아래 표 A
3. **실행 폴더 의존성**: `run_ops.sh`의 `uv sync` 묶음에 `--extra push --extra admin`(브랜치 `final-ops`에서 고침). 손으로 할 때는 `uv sync --extra video --extra embed --extra push --extra admin`
4. **알림 키**(한 번): `uv run python -m trendsit push keygen`(값은 출력 안 함, `~/.config/trendsit/`)
5. **실행 기록 쪽**: 다음 `publish --site-only`(또는 nightly)가 `site` 옆에 `site_admin/runs`를 만든다. 실행 폴더에서는 `site`가 작업 폴더로 가는 링크라 `site_admin`은 실행 폴더에 생긴다(`TRENDSIT_ADMIN_RUNS_DIR` 기본값과 같음)
6. **launchd** `~/Library/LaunchAgents/com.jiseop.trendsit-admin.plist`(포트 8790, 127.0.0.1만)
   ```xml
   <key>Label</key><string>com.jiseop.trendsit-admin</string>
   <key>ProgramArguments</key><array>
     <string>/Users/<사용자>/.local/bin/uv</string><string>run</string><string>python</string>
     <string>-m</string><string>trendsit</string><string>admin</string><string>serve</string>
     <string>--port</string><string>8790</string></array>
   <key>WorkingDirectory</key><string>/Users/<사용자>/Claude/projects/trendsit-run</string>
   <key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
   <key>StandardErrorPath</key><string>/Users/<사용자>/Library/Logs/trendsit-admin.log</string>
   ```
   `launchctl bootstrap gui/$(id -u) …plist`. 실행 폴더는 ops 실행마다 `reset --hard`되므로 `scripts/run_ops.sh`가 ops(nightly·weekly) 끝에 성공·실패와 무관하게 `launchctl kickstart -k gui/$(id -u)/com.jiseop.trendsit-admin`(설계 10장 Q7, 서비스가 등록돼 있을 때만, 실패해도 ops 종료 코드 불변, 로그 `data/logs/ops/<날짜>-<job>.log`). `data/`는 심볼릭 링크라 같은 `data/admin`을 본다. 시작 뒤 몇 초간 지난주 낱말 표를 미리 만든다(첫 미리보기 약 4초 → 이후 0.3초)
7. **로컬 확인**: 표 B
8. **터널 경로 규칙**: `~/.cloudflared/config.yml`의 trendsit 규칙 **위에**
   ```yaml
   - hostname: trendsit.jiseop.com
     path: ^/admin(/.*)?$
     service: http://127.0.0.1:8790
   ```
   `cloudflared tunnel ingress validate` → `cloudflared tunnel ingress rule https://trendsit.jiseop.com/admin/rules`(8790) → `…/`(8788) → `launchctl kickstart -k gui/$(id -u)/com.cloudflare.cloudflared`
9. **확인**: 표 C. 하나라도 200이면 즉시 8의 규칙을 지운다
10. **아이폰 시험**(사용자): 아래 2.1
11. 홈서버 문서의 포트 표(8790)와 Access 앱 목록(두 개)에 적는다

### 2.1 아이폰 시험 순서(사용자)

1. Safari로 `https://trendsit.jiseop.com/admin/` → Access 로그인 → 관리 홈의 네 단계 흐름이 보이는지
2. 기준 설정 → 키워드 하나 끄기 → "지난주 기준 미리보기" 수치 → 저장 → 관리 홈 "적용 대기"에 한 줄 → (다음 nightly 뒤) 사라짐. 확인 뒤 되돌리기
3. 정렬 기준 − / + 연타·길게 누르기: 화면 확대·글자 선택이 없는지(실기 확인 항목)
4. 알림: Safari 공유 → 홈 화면에 추가 → 홈 화면 앱에서 `/admin/notify` → "이 기기 등록"(알림 허용) → "이 기기: 등록됨" → "시험 알림 보내기" → 잠금 화면에 "이번 주 브리핑이 도착했습니다 / from trends:IT / 11월 4주차 · 토픽 17개"(가장 최근 발행 주, 실제 알림과 같은 문구. 관리 화면에 "시험 알림 보냄"). 홈 화면 앱에 Access 쿠키가 없으면 PC 관리 화면에서 "등록 코드 발급" → 앱에서 `/admin/push/claim/`에 코드 입력
5. 알림 항목 "브리핑 도착" 사용 → 저장(기기가 있어야 켤 수 있음). 월요일 발행 뒤 알림이 오는지
6. "이 기기 해제" → 등록 안 됨, 시험 알림이 오지 않는지

## 3. 확인용 curl 표

A. Access만 만든 뒤(터널 규칙 전)

| 명령 | 기대 |
|---|---|
| `curl -s -o /dev/null -w "%{http_code}" https://trendsit.jiseop.com/admin/` | 302(Access 로그인) |
| 같은 명령으로 `/` | 200 |

B. 로컬(맥에서, 서버만 띄운 뒤)

| 명령 | 기대 |
|---|---|
| `curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8790/admin/` | 401(JWT 없음) |
| `curl -s -H "Cf-Access-Jwt-Assertion: x" http://127.0.0.1:8790/admin/api/state` | 403 `{"error": "인증 확인 실패"}` |
| `curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8790/` | 401(인증이 경로 확인보다 먼저) |
| `lsof -nP -iTCP:8790 -sTCP:LISTEN` | `127.0.0.1:8790`만(`*:8790` 아님) |
| `tail ~/Library/Logs/trendsit-admin.log` | "인증 Access", 경고 배너 없음 |

C. 터널 규칙 뒤, 로그인 없이(모두 302 또는 401/403/404, **200이면 안 됨**)

| 경로 | 기대 |
|---|---|
| `/admin`, `/admin/`, `/admin/rules`, `/admin/api/state`, `/admin/api/week`, `/admin/static/a.js`, `/admin/runs/`, `/admin/push/api/subscriptions` | 302 |
| `/admin/push/claim/` | 200(코드 입력 화면) 또는 503(키 없음). **이 경로만** 로그인 없이 열림 |
| `/%61dmin/`, `//admin/`, `/ADMIN/`, `/admin%2f`, `/admin/..%2f` | 302 또는 404 |
| `curl -s -X POST -H "Content-Type: application/json" -d '{}' https://trendsit.jiseop.com/admin/api/keywords` | 302 또는 403 |
| `/`, `/week/…` | 200(공개 그대로). `/sources/`·`/keywords/`·`/runs/`는 `/`로 보내는 쪽 |

D. 로그인한 브라우저에서(개발자 도구로 확인)

| 확인 | 기대 |
|---|---|
| `/admin/` 응답 헤더 | `Set-Cookie: __Host-trendsit_admin=…; Path=/; HttpOnly; SameSite=Strict; Secure`, CSP에 `script-src 'nonce-…'` |
| 키워드 하나 끄기 | 200, `data/admin/keywords.yaml`과 `history/`에 한 줄 |
| 다른 사이트에서 같은 요청(Origin 다름) | 403 |

## 4. 되돌리는 법

| 상황 | 방법 |
|---|---|
| 설정 하나를 잘못 바꿈 | 관리 화면 "바꾼 이력"의 "이 변경 전으로"(`POST /admin/api/revert {id}`) |
| 덮어쓰기 전체를 당장 끄기 | 실행 폴더 환경에 `TRENDSIT_ADMIN_OVERLAY=0`(launchd·`run_ops.sh`), 또는 `mv data/admin data/admin.off`. 다음 단계부터 기본값 |
| 손으로 고친 파일이 틀림 | 아무것도 안 해도 nightly는 그 파일만 기본값으로 돈다(attention 기록). 관리 화면 상태의 `overlay.errors`에 이유 |
| 관리 서버 자체를 내림 | 터널 경로 규칙 삭제 → cloudflared 재시작 → `launchctl bootout gui/$(id -u)/com.jiseop.trendsit-admin`. 덮어쓰기 파일은 남아 계속 적용되므로 필요하면 위 줄 |
| 코드 되돌리기 | `final-admin` 병합 커밋 revert. `data/admin`은 git 밖이라 그대로 남는다(지워도 됨) |

## 5. API 표(1단계)

모든 요청에 Access JWT. 쓰기(POST·PUT·PATCH·DELETE)는 Origin·`X-Admin-Token`(쿠키와 같은 값)·`Content-Type: application/json`·본문 64KB 이하.

| 메서드·경로 | 용도 |
|---|---|
| GET `/admin/` | 최소 화면(시안으로 교체 예정). CSRF 토큰 발급 |
| GET `/admin/static/site.css` | 공개 사이트 CSS(`site_src/tokens.css` + `trendsit.css`) 그대로 |
| GET `/admin/api/state` | 덮어쓰기 해시·오류, 적용 대기, 마지막 nightly(범위 있는 것)·weekly, 수 |
| GET `/admin/api/keywords` | 키워드별 이름·설명·켜짐·출처(default/added)·관리 칸(source, definition, aliases, removed_aliases, 다시 만들기 대기)·지난 7일 건수, 제외어 |
| POST `/admin/api/keywords` | 추가 `{name, note?, enabled?, id?}`(정의·별칭은 받지 않음, pending으로 시작) |
| PUT·PATCH `/admin/api/keywords/{id}` | 이름·설명·켜짐 수정(보낸 칸만) |
| DELETE `/admin/api/keywords/{id}` | 사용자 항목 지우기(기본 키워드는 기본값으로, 추가 키워드는 삭제) |
| POST `/admin/api/keywords/{id}/remove-alias` · `restore-alias` | 별칭 하나 빼기·되살리기 `{alias}` |
| POST `/admin/api/keywords/{id}/regenerate` | 다시 만들기 요청(플래그만, `{}`) |
| GET `/admin/api/keywords/{id}/preview?remove=<별칭>` | 지난 7일 글 중 이 키워드로 걸린 건수·예시, 별칭을 빼면 빠지는 건수·통과→걸러짐 수·예시(DB 읽기만) |
| PUT `/admin/api/exclude` | 제외어 `{add, remove}`(기본 제외어 빼기 포함) |
| GET `/admin/api/sources` | 소스별 유형·켜짐·우선순위·유형별 설정·지난 7일 건수·마지막 수집 |
| PATCH `/admin/api/sources/{id}` | `{enabled?, priority?, options?}`(options: `request_interval_s`, arxiv·hackernews 칸) |
| POST `/admin/api/sources/probe` | 시험 수집 `{url}` → `{probe_id, expires_in, result}`(5초에 1번, 동시 1개) |
| POST `/admin/api/sources` | 등록 `{probe_id, id?, name?, kind?, options?}`. 프로브가 등록 가능이라 한 것만, 10분 안에 한 번 |
| DELETE `/admin/api/sources/{id}` | 추가한 소스만(기본 소스는 끄기만) |
| GET `/admin/api/history` · POST `/admin/api/revert` | 이력, `{id}` 그 변경 전으로 |

### 5.1 B단계에서 더한 것(12/1)

| 메서드·경로 | 용도 |
|---|---|
| GET `/admin/`, `/admin/find`, `/admin/rules`, `/admin/sources`, `/admin/runs`, `/admin/notify` | 화면 6개(CSRF 토큰 발급, CSP nonce) |
| GET `/admin/static/{a,rank,home,find,rules,sources,runs,notify}.js`, `admin.css`, `site.css`, `fonts.css`, `fonts/Pretendard-*.woff2` | 화면 자원(목록에 있는 파일만) |
| GET `/admin/runs/<주>/…` | 옮긴 실행 기록 상세(정적, `TRENDSIT_ADMIN_RUNS_DIR` 밖은 404) |
| GET `/admin/api/week` | 지난주 흐름(네 단계 수치), 소스별 건수, 켠 수, 토픽 수·정렬 방식, 알림 상태, 적용 대기, 최근 실행 |
| GET `/admin/api/week/items` | 지난주 글의 행방(`fate.py`)과 지금 기준의 키워드 단계 결과(`ks`) |
| GET `/admin/api/keywords/stats` | 키워드별 지난주 일치·단독 일치·별칭별 건수, 제외어별 건수 |
| POST `/admin/api/keywords/preview` | 일괄 미리보기 `{keywords:{id:bool}, add:[이름], exclude_add, exclude_remove}` → 통과 전후·추가·제외·예시·판정 정의가 바뀌는 키워드(쓰기 없음) |
| GET `/admin/api/find/keyword-count?name=` | 이름 하나로 지난주 "키워드 미일치" 글 중 걸리는 수 |
| GET `/admin/api/rank` · POST `/admin/api/rank/preview` · PUT `/admin/api/rank` | 정렬 기준(특징 파일 `data/admin/rank_features/<주>.json`), 미리보기, 저장 `{mode, weights}`(가중치는 넣은 값 그대로 저장, 계산할 때 비율로) |
| GET·PUT `/admin/api/topics` | 토픽 수(4~편집 후보 수), 예상 시간·비용(최근 주간 발행의 토픽당 실측) |
| GET `/admin/api/runs` | 최근 실행(실패 단계 포함), 주간 발행 |
| GET·PUT `/admin/api/notify` | 알림 항목(브리핑 도착·실행 실패). 등록 기기가 없으면 켜기 409 |
| GET `/admin/api/pending` | 적용 대기(이력 중 마지막 실행 뒤의 것) |
| GET `/admin/api/sources/candidates` | 추천 소스(`config/sources.candidates.yaml` 중 없는 것) |
| `/admin/push/api/{subscriptions,subscribe,unsubscribe,test,code}` | 알림 모듈(trendsit/push) 그대로. 쓰기는 관리 API와 같은 Origin·토큰 검사. 기기 목록에 마지막 발송 성공·실패, 만료(404·410) 정리 기록 |
| `/admin/push/claim/…` | 코드 등록(Access Bypass, JWT 없이) |

새 덮어쓰기 파일: `data/admin/brief.yaml`(`topics_max`, `rank`), `data/admin/notify.yaml`(`on_publish`, `on_nightly_failure`). 둘 다 이력·되돌리기 대상. 지난 주차 특징 파일은 `uv run python -m trendsit admin features --week 2026-W48`(로컬 임베딩, 로컬 모델 시간대에)

## 6. 키워드 자동 확장(설계만, 구현은 레인 R 뒤)

- 저장: `data/admin/keywords_managed.yaml` `keywords: {<id>: {for_name, definition, aliases, generated_at, generator}}`. 관리 서버는 읽기만, 확장기만 쓴다(`overlay.write_managed`, 원자적 교체, 정의 10~300자·별칭 50개 검증)
- 대상: `overlay.expansion_requests()` → 켜진 키워드 중 `pending`(관리 칸이 없거나 이름이 바뀜) 또는 `regenerate`(요청 시각 > 만든 시각). 사용자가 뺀 별칭(`removed_aliases`)을 같이 넘겨 다시 넣지 않게 한다(넣어도 병합 때 빠진다)
- 자리: nightly 첫 단계 `uv run python -m trendsit keywords expand`(새 명령, 키워드당 1회 LLM). 실패한 키워드는 쓰지 않고 넘어가며, 그 키워드는 이름만으로 계속 돈다(별칭 = 이름, 정의 = `name_only_definition`)
- 해시: 적용 대기 해시는 사람 파일만 센다(`keywords_managed.yaml`은 nightly 안에서 바뀌므로 제외)
