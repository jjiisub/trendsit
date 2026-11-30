# ADMIN 운영: 관리 서버를 실서비스에 붙이는 순서

> 2026-11-30, 레인 A 1단계 구현(`final-admin`). 설계는 `ADMIN_설계.md`. 이 문서의 명령은 **메인이 사용자 승인 뒤에** 실행한다(레인은 실행하지 않았다).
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
| `TRENDSIT_ADMIN_INSECURE_NO_ACCESS` | `1`이면 JWT 검증을 끈다. **로컬 개발 전용**, 시작 로그에 큰 경고, `http://127.0.0.1:<포트>` Origin 허용, 쿠키에 Secure 없음 | 꺼짐 |

Access 설정이 없고 검증 끄기도 없으면 서버는 **시작을 거부**한다(헤더 없는 요청이 열려 있는 상태가 생기지 않게). `admin_access.json` 모양: `{"team_domain": "<팀>.cloudflareaccess.com", "aud": "<AUD 태그>"}`, 권한 600.

## 2. 붙이는 순서 (순서가 중요: Access → 서버 → 터널)

1. **Access 경로 앱 만들기**: self-hosted, 도메인 `trendsit.jiseop.com/admin`, 기존 앱과 같은 정책(본인 메일만, One-time PIN). 홈서버 문서 "새 앱 붙이는 절차" 1)과 같고 `domain`만 경로 포함. AUD 태그와 팀 도메인을 `~/.config/trendsit/admin_access.json`에 적는다
2. **확인(터널 규칙 전)**: 아래 표 A
3. **실행 폴더에 의존성**: `cd ~/Claude/projects/trendsit-run && uv sync --extra admin …`(지금 쓰는 묶음 유지)
4. **launchd** `~/Library/LaunchAgents/com.jiseop.trendsit-admin.plist`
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
   `launchctl bootstrap gui/$(id -u) …plist`. 실행 폴더는 밤마다 `reset --hard`되므로 nightly 끝에 `launchctl kickstart -k gui/$(id -u)/com.jiseop.trendsit-admin`을 넣거나(설계 10장 Q7) 작업 폴더에서 돌린다. `data/`는 심볼릭 링크라 어느 쪽이든 같은 `data/admin`을 본다
5. **로컬 확인**: 표 B
6. **터널 경로 규칙**: `~/.cloudflared/config.yml`의 trendsit 규칙 **위에**
   ```yaml
   - hostname: trendsit.jiseop.com
     path: ^/admin(/.*)?$
     service: http://127.0.0.1:8790
   ```
   `cloudflared tunnel ingress validate` → `cloudflared tunnel ingress rule https://trendsit.jiseop.com/admin/keywords`(8790) → `…/`(8788) → `launchctl kickstart -k gui/$(id -u)/com.cloudflare.cloudflared`
7. **확인**: 표 C. 하나라도 200이면 즉시 6의 규칙을 지운다
8. 아이폰 Safari: Access 로그인 → `/admin/` → 키워드 1개 끄기 → 상태의 "적용 대기" true → 다음 nightly 뒤 false(그 nightly 행 `summary_json.config_overlay.hash`)
9. 홈서버 문서의 포트 표(8790)와 Access 앱 목록에 적는다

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
| `/admin`, `/admin/`, `/admin/api/state`, `/admin/api/keywords`, `/admin/static/site.css` | 302 |
| `/%61dmin/`, `//admin/`, `/ADMIN/`, `/admin%2f`, `/admin/..%2f` | 302 또는 404 |
| `curl -s -X POST -H "Content-Type: application/json" -d '{}' https://trendsit.jiseop.com/admin/api/keywords` | 302 또는 403 |
| `/`, `/week/…`, `/sources/` | 200(공개 그대로) |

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

## 6. 키워드 자동 확장(설계만, 구현은 레인 R 뒤)

- 저장: `data/admin/keywords_managed.yaml` `keywords: {<id>: {for_name, definition, aliases, generated_at, generator}}`. 관리 서버는 읽기만, 확장기만 쓴다(`overlay.write_managed`, 원자적 교체, 정의 10~300자·별칭 50개 검증)
- 대상: `overlay.expansion_requests()` → 켜진 키워드 중 `pending`(관리 칸이 없거나 이름이 바뀜) 또는 `regenerate`(요청 시각 > 만든 시각). 사용자가 뺀 별칭(`removed_aliases`)을 같이 넘겨 다시 넣지 않게 한다(넣어도 병합 때 빠진다)
- 자리: nightly 첫 단계 `uv run python -m trendsit keywords expand`(새 명령, 키워드당 1회 LLM). 실패한 키워드는 쓰지 않고 넘어가며, 그 키워드는 이름만으로 계속 돈다(별칭 = 이름, 정의 = `name_only_definition`)
- 해시: 적용 대기 해시는 사람 파일만 센다(`keywords_managed.yaml`은 nightly 안에서 바뀌므로 제외)
