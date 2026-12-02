# PAGES 운영: 공개 사이트를 Cloudflare가 내보내기

> 2026-12-02, 브랜치 `fix-pages`. 공개 사이트(`site/`)는 집 맥의 정적 파일 서버(터널 → 8788) 대신 Cloudflare가 낸다. 관리 화면 `/admin/*`만 지금처럼 Access → 터널 → 집 맥(8790).
> 저장소가 공개라서 계정 id·토큰·메일은 적지 않는다. 실제 값은 홈서버 문서(`~/Claude/projects/infra/README.md`)와 `~/.config/trendsit/pages.env`에만 둔다.

## 1. 구조

```
읽는 사람 → Cloudflare 엣지(HTTPS·봇 차단·속도 제한) → 라우트 trendsit.jiseop.com/*      → Worker trendsit-site(정적 자산 = site/)   ← 집 맥을 거치지 않음
나(관리)  → Cloudflare 엣지 → [Access 로그인]        → 라우트 trendsit.jiseop.com/admin* → Worker 없음 → 터널 → 집 맥 :8790
집 맥: nightly·weekly(run_ops.sh) 끝에 site/ 빌드본을 올림(바깥으로 나가는 한 방향)
```

- **Workers 정적 자산**(코드 없는 Worker)을 쓴다. wrangler 4.170부터 `wrangler pages …`는 "Pages가 Workers에 합쳐졌다"며 Workers로 넘긴다. 정적 자산 요청은 Worker 코드를 돌리지 않아 무료 요청 한도(하루 10만)에 들지 않는다.
- `/admin*`은 **Worker가 붙지 않은 라우트**라 Worker를 전혀 거치지 않고 지금과 같은 길(Access → 터널)로 간다. Worker 안에서 경로를 판정하는 코드가 없다.
  - Cloudflare가 라우트를 고르기 전에 주소를 정규화한다: `//admin/`, `/%61dmin/`, `/admin%2f`도 `/admin*` 라우트로 간다(= 지금과 같은 결과, 운영 문서 ADMIN_운영 표 C).
  - 라우트 비교는 대소문자를 가린다: `/ADMIN/`, `/Admin/rules`는 정적 자산으로 가서 404(관리 서버에 닿지 않음).
- 설정: `ops/site-worker/wrangler.jsonc`(Worker 이름 `trendsit-site`, `html_handling: auto-trailing-slash`, `not_found_handling: 404-page`, `workers_dev: false` = 두 번째 공개 주소 없음). **라우트는 설정 파일에 넣지 않는다**(배포 때마다 라우트를 다시 만들면 "라우트 삭제 = 되돌리기"가 다음 nightly에 풀린다). 라우트는 4장의 API로만.
- 관리용 `site_admin/`은 `site/` 밖이라 올라가지 않는다.

## 2. 올리는 법

| 언제 | 무엇 |
|---|---|
| nightly·weekly | `scripts/run_ops.sh`가 ops 끝(관리 서버 다시 시작 뒤)에 `bash scripts/deploy_pages.sh`. ops 성공·실패와 무관, 올리기 실패해도 종료 코드는 ops의 것. 로그 `data/logs/ops/<날짜>-<job>.log`에 한 줄 |
| 손으로 발행한 뒤 | `uv run python -m trendsit publish --site-only && bash scripts/deploy_pages.sh` (`publish --week …`도 같음. 안 올리면 다음 nightly가 올린다) |

- `deploy_pages.sh`: `site/`의 필수 파일(`index.html`, `404.html`, `about/index.html`, `manifest.webmanifest`)이 없으면 올리지 않는다(빈 사이트로 덮지 않게). `npx -y wrangler@<고정 버전> deploy --config ops/site-worker/wrangler.jsonc --assets <site 실제 경로>`. 바뀐 파일만 올라간다(보통 10초 안팎). 시간 상한 600초(`TRENDSIT_PAGES_TIMEOUT`).
- 출력은 한 줄: `사이트 올림 (Current Version ID: …)` / `사이트 올리기 실패: …` / `사이트 올리기 건너뜀: 설정 없음`. wrangler 전체 출력은 `data/logs/ops/pages-deploy.log`(매번 덮어씀).
- 종료 코드: 0 올림, 1 실패, 2 설정 파일 없음(개발 worktree·CI에서는 아무것도 하지 않음).
- 실패하면 Cloudflare는 마지막으로 올린 판을 계속 낸다. 다음 실행이 `site/` 전체를 다시 맞추므로 따로 재시도하지 않는다.
- 설정 파일 `~/.config/trendsit/pages.env`(권한 600, 저장소 밖):
  ```
  CLOUDFLARE_ACCOUNT_ID=<계정 id>
  NODE_BIN=<npx가 있는 폴더>        # launchd의 PATH에는 node가 없다
  CF_TOKEN_FILE=<토큰 파일>          # 선택. 기본 ~/.cloudflared/api-token
  ```
  토큰은 wrangler 명령의 환경 변수로만 넘기고 출력·로그에 남기지 않는다. 필요한 권한: Account — Workers Scripts Edit.
- wrangler 버전은 스크립트의 `WRANGLER=`에 고정. 첫 실행은 npx가 내려받는다(~/.npm 캐시). 버전을 바꿀 때는 손으로 한 번 올려 본 뒤.

## 3. 지금 정적 서버와 다른 점

| 요청 | 집 맥 정적 서버(전) | Cloudflare(후) | 영향 |
|---|---|---|---|
| `/about`, `/topic/x`, `/week/…` (끝 `/` 없음) | 301 → 끝 `/` | **307** → 끝 `/` | 같은 쪽으로 감. 사이트 안 링크는 모두 끝 `/`가 있음 |
| `/index.html` | 200 | 307 → `/` | 같은 문서 |
| `/404.html` | 200 | 307 → `/404` → 404 쪽 | 직접 열 일 없음 |
| 없는 주소 | 404 + `404.html`, `text/html; charset=utf-8` | 404 + `404.html`, `text/html` | 문서에 `<meta charset="utf-8">` |
| `favicon.ico` 형식 | `image/x-icon` | `image/vnd.microsoft.icon` | 없음 |
| 정적 파일 캐시 | 엣지가 4시간 붙듦(`max-age=14400`) — 그래서 바뀐 `og-image.png`가 옛 판으로 나간 적 있음 | `public, max-age=0, must-revalidate` + ETag(바뀌면 바로) | 나아짐 |
| 그 밖(본문, `manifest.webmanifest`·`sw.js`·글꼴 형식, X-Frame-Options 없음) | | 같음(본문 해시가 `site/` 파일과 같음) | |

## 4. 라우트 켜기·되돌리기(메인, API)

`T=$(cat ~/.cloudflared/api-token)`, `Z=<zone id>`. 02:00 nightly·월 07:00 weekly 전후에는 하지 않는다.

```bash
API=https://api.cloudflare.com/client/v4/zones/$Z/workers/routes
# 켜기: 관리 경로 제외(Worker 없음) 먼저, 그다음 전체
curl -s -X POST -H "Authorization: Bearer $T" -H "Content-Type: application/json" $API -d '{"pattern":"trendsit.jiseop.com/admin*"}'
curl -s -X POST -H "Authorization: Bearer $T" -H "Content-Type: application/json" $API -d '{"pattern":"trendsit.jiseop.com/*","script":"trendsit-site","request_limit_fail_open":true}'
# 확인
curl -s -H "Authorization: Bearer $T" $API
# 되돌리기(한 번): trendsit.jiseop.com/* 라우트 삭제 → 다시 터널 → 8788(정적 서버는 계속 site/를 냄)
curl -s -X DELETE -H "Authorization: Bearer $T" $API/<그 라우트 id>
```

- `request_limit_fail_open`: 무료 한도를 넘기면 오류 대신 원본(터널)으로. 정적 자산 요청은 한도에 들지 않으므로 보험.
- DNS·터널 설정(`config.yml`)·Access 앱은 바꾸지 않는다. 호스트는 계속 터널을 가리키고 라우트가 앞에서 가로챈다.
- 8788 정적 서버(launchd `com.jiseop.trendsit-web`)는 되돌리기용으로 당분간 남긴다.

## 5. 확인 표(라우트 켠 뒤)

| 확인 | 기대 |
|---|---|
| `/`, `/about/`, `/week/<주>/`, `/topic/<id>/`, 정적 파일 | 200, 본문 = `site/`의 그 파일(봇 탐지 스크립트·분석 비컨은 Cloudflare가 HTML에 끼워 넣음) |
| 없는 주소 | 404, `404.html` 본문 |
| 공개 요청 동안 `~/Library/Logs/trendsit-web.log` | 새 줄 없음(집 맥을 거치지 않음) |
| 8788 서버를 잠깐 내림(`launchctl bootout …`, 끝나면 다시 `bootstrap`) | 공개 사이트 200 |
| 로그인 없이 ADMIN_운영 표 C 전부 | `/admin…` 302, `/admin/push/claim/` 200, 우회 경로 302 또는 404 |
| 소개 장면 5의 액자(iframe, 같은 출처), 목록 → 상세(fetch) | 열림(WebKit) |
| `manifest.webmanifest`·`sw.js` | 200, `application/manifest+json`·`text/javascript` |
