# PUSH 설계: 내 아이폰으로 새 브리핑 알림 (5단계, 2026-11-30)

> 기획 121 P절의 부품 회차 결과. 범위는 공개 정적 파일, 구독·발송 모듈, ops 훅(기본 꺼짐), 로컬 검증까지다. 실서비스 연결(터널·Access·launchd)과 아이폰 실기기 시험은 메인과 사용자가 한다.
> 확인 수준: [공식] 공식 문서 / [사례] 실사용 보고 / [추론] 이 문서의 판단 / [실측] 이 회차에 로컬에서 돌려 본 것.

## 1. 원칙
- 사용자 1명, 기기 여러 대. 계정은 만들지 않는다
- 공개 사이트는 정적 파일만 둔다. `manifest.webmanifest`·`icon-192.png`·`sw.js`, 모든 페이지 head의 `<link rel="manifest">`. 공개 페이지에는 여전히 스크립트·버튼이 없다(check.py C-4·C-5 그대로 통과)
- 서비스워커 등록·권한 요청·구독은 `/admin/push/` 화면이 한다. 같은 출처의 `/sw.js`를 scope `/`로 등록하므로 공개 페이지에 스크립트가 없어도 사이트 전체가 이 서비스워커 범위에 든다
- 구독 등록 API는 `/admin/push/` 아래에만 둔다(Cloudflare Access 뒤). 예외는 코드 등록 경로 `/admin/push/claim/` 하나다(4장). 발급된 코드가 없으면 이 경로는 본문도 읽지 않고 404를 돌려준다
- 발송은 집 맥의 ops 프로세스가 밖으로 보내는 요청뿐이다. 공개 쪽으로 들어오는 동적 요청과 LLM 호출은 없다
- 알림 실패는 발행·nightly 결과를 바꾸지 않는다

## 2. 구성

| 부품 | 위치 | 하는 일 |
|---|---|---|
| 매니페스트 | `site_src/static/manifest.webmanifest` | `display: standalone`, `start_url`·`scope` `/`, 아이콘 192·512·180 |
| 아이콘 | `site_src/static/icon-192.png` | 기존 `icon-512.png`(T 워드마크 로고)를 `sips`로 줄인 것. 새로 그리지 않았다 |
| 서비스워커 | `site_src/static/sw.js` | push를 받으면 반드시 알림을 띄운다(본문이 깨지거나 비어도 "TrendsIT / 새 소식"). 알림을 누르면 열린 창을 그 주소로 옮기고, 실패하거나 창이 없으면 새 창. 주소는 이 사이트의 경로만 쓴다. fetch 처리는 없다(캐시 안 함, `/admin/` 로그인 흐름에 끼어들지 않음) |
| head 태그 | `site_src/build.py` `page()` | `<link rel="manifest" href="/manifest.webmanifest">` 한 줄 |
| 구독 저장소 | `trendsit/push/store.py` | `push_subscriptions.json` 읽기·쓰기(flock, 임시 파일 rename, 권한 600). endpoint 기준 중복 제거, 최대 10개(넘으면 오래된 것부터 밀어냄), 형식 검사(https endpoint, p256dh 65바이트, auth 16바이트). 일회용 등록 코드(`push_codes.json`, 해시만 저장) |
| 발송 | `trendsit/push/send.py` | VAPID 키 생성(P-256, 개인키 600), `send_all`. pywebpush를 쓰고, 404·410이면 구독을 지운다. 그 밖의 실패는 결과 한 줄로만 남기고 예외는 밖으로 내지 않는다 |
| 요청 처리기 | `trendsit/push/web.py` | 서버 종류와 무관한 `PushApp.handle(method, path, headers, body) → (status, headers, body)`. 표준 라이브러리 서버 어댑터 `make_handler`, 로컬 확인용 `serve`. 등록 화면 HTML(`register_html`)과 JS(`JS`) |
| ops 훅 | `trendsit/push/hooks.py` + `trendsit/ops.py` 두 곳 | weekly publish 성공 직후 `published`, nightly status가 ok가 아닐 때 `nightly_failed` |
| 설정 | `config/ops.yaml` `push:`, `trendsit/core/config.py` `PushOps` | `on_publish`·`on_nightly_failure` 기본 false. `vapid_subject` 기본 `https://trendsit.jiseop.com`. `push` 칸이 없어도 기본값(꺼짐) |
| CLI | `trendsit/cli_push.py` | `trendsit push keygen [--force] / list / remove <id> / code / test [--title --body --path] / serve [--port 8793 --site site]` |
| 의존성 | `pyproject.toml` 선택 묶음 `push = ["pywebpush>=2.0"]`, `uv.lock` 갱신 | 운영에서는 `run_ops.sh`의 `uv sync`에 `--extra push`를 붙여야 한다(6장). 없으면 훅이 "준비: ModuleNotFoundError" 한 줄만 남기고 지나간다 |

파일 위치는 저장소 밖 `~/.config/trendsit/`이다. 환경 변수 `TRENDSIT_PUSH_DIR`로 바꿀 수 있고, 테스트는 임시 폴더를 쓴다.
- `push_vapid_private.pem`(600), `push_vapid_public.txt`
- `push_subscriptions.json`(600), `push_codes.json`(600)
- 각 파일의 `.lock`

### 2.1 알림 내용
페이로드는 Declarative Web Push 형식이다. iOS 18.4 이상에서는 서비스워커가 실패해도 이 JSON만으로 알림이 뜨고, `sw.js`도 같은 JSON을 읽는다. 평평한 `{title, body, url}`도 받는다.

```json
{"web_push": 8030, "notification": {"title": "이번 주 브리핑이 도착했습니다", "body": "11월 4주차 · 토픽 17개",
 "navigate": "https://trendsit.jiseop.com/week/2026-w48/", "tag": "week-2026-W48"}}
```

| 때 | 제목 | 본문 | 누르면 |
|---|---|---|---|
| weekly publish 성공 | 이번 주 브리핑이 도착했습니다 | `<주차 이름> · 토픽 <n>개`(예: 11월 4주차 · 토픽 17개. 수는 그 주 현재판에서 목록에 보이는 토픽, 못 구하면 주차만) | `/week/<주 소문자>/` |
| nightly partial·failed | 밤 실행 실패 | `<월/일> 수집 · <실패 단계 이름>`(예: 12/2 수집 · 수집, 요약) | `/admin/runs/` |
| 시험(관리 화면) | 가장 최근 발행 주의 publish 알림과 같음 | 같음 | 같음 |

아이폰 홈 화면 앱 알림은 제목 / "from trends:IT"(iOS가 붙이는 앱 이름, 바꿀 수 없음) / 본문 세 줄로 보인다. 그래서 제목에 워드마크를 쓰지 않는다(2026-12-02 실기 확인). 시험 알림도 실제와 같은 문구로 보내고, 시험임은 관리 화면(미리보기 아래 "시험 알림 보냄")에만 표시한다. 관리 화면 미리보기 카드도 같은 세 줄 모양.

헤더는 TTL 86400, Urgency normal, aes128gcm이다. 페이로드가 3000바이트를 넘으면 보내지 않는다(애플 상한 4KB).

### 2.2 요청 경로 (prefix `/admin/push`)

| 경로 | 보호 | 내용 |
|---|---|---|
| GET `/` · `/app.js` | Access | 관리 화면(이 기기 등록, 시험 발송, 기기 목록·삭제, 등록 코드 발급) |
| GET `/api/subscriptions` | Access | id(endpoint 해시 12자)·라벨·호스트·날짜. endpoint와 키는 내보내지 않는다 |
| POST `/api/subscribe` · `/api/unsubscribe` · `/api/test` · `/api/code` | Access | 구독 추가, 삭제(id), 시험 발송, 코드 발급 |
| GET `/claim/` · `/claim/app.js` · `/claim/manifest.webmanifest` | Bypass | 코드 입력 화면. 홈 화면 앱의 시작 주소이고, 매니페스트는 `start_url /admin/push/claim/`, `scope /`, `id /` |
| POST `/claim/` | Bypass | `{code, subscription, label}`. 코드가 없거나 만료면 404, 틀리면 403(남은 횟수 −1), 맞으면 201 |

모든 POST에 공통으로 거는 조건이다.
- Content-Type은 `application/json`만 받는다. 단순 폼 요청을 막고, 다른 출처라면 사전 요청이 필요해진다
- Origin이 있으면 Host와 같아야 한다
- 본문은 4KB 이하
- HTML 응답에는 CSP(`script-src 'self'`, `frame-ancestors 'none'`)와 `Cache-Control: no-store`를 붙인다

`PushApp(authorize=...)`는 관리 경로마다 요청 헤더를 넘겨 허용 여부를 묻는 자리다. 레인 A 서버가 Access JWT(`Cf-Access-Jwt-Assertion`) 검증을 여기에 넣는다. 기본값은 모두 허용이고, 서버가 127.0.0.1에만 묶여 터널을 거쳐야만 닿는다는 것을 전제로 한다.

### 2.3 레인 A 서버에 붙이는 법
```python
from trendsit.push.web import PushApp
push = PushApp(authorize=verify_access_jwt)           # 키·구독은 ~/.config/trendsit
if push.handles(path):
    status, headers, body = push.handle(method, path, request_headers, request_body)
```
표준 라이브러리 서버라면 `make_handler(push)`를 그대로 쓰면 된다. 화면 모양(STYLE·문구)은 최소한으로만 만들었으므로 레인 A의 디자인 시안이 정해지면 그 틀에 맞춘다. JS의 요소 id는 `sub`, `test`, `issue`, `label`, `subs`, `msg`, `code`, `go`이고, body의 `data-mode`·`data-prefix`·`data-key`를 계약으로 쓴다.

## 3. iOS 조사 (2026-11-30, 웹 조사)

### 3.1 iOS Web Push 조건
- [공식] iOS·iPadOS 16.4 이상에서, 홈 화면에 추가한 웹앱에서만 된다. 매니페스트 `display`가 standalone 또는 fullscreen이 아니면 북마크로만 저장된다. 권한 요청은 사용자 동작(버튼)에서 해야 한다. 알림은 집중 모드를 따르고, 집중 설정은 매니페스트 id로 기기끼리 동기화된다. 출처: [WebKit 블로그 "Web Push for Web Apps on iOS and iPadOS"](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/) (2023-02-16)
- [공식] 구독 메서드는 제스처 처리기에서 곧바로 부른다. 푸시를 받으면 반드시 알림을 띄워야 한다(보이지 않는 푸시 미지원, 어기면 권한 회수). 그 밖의 조건이다.
  - 페이로드 4KB, 넘으면 413
  - TTL 필수, 최대 30일 보관
  - Urgency는 4단계 중 하나
  - VAPID `sub`은 URL 또는 `mailto:`
  - `aud`는 푸시 서비스 출처, `exp`는 하루 이내. 어기면 403 BadJwtToken
  - 410이면 구독 삭제
  - 방화벽에서는 `*.push.apple.com`을 열어 둔다(endpoint는 `web.push.apple.com`)

  출처: [Apple 문서 "Sending web push notifications in web apps and browsers"](https://developer.apple.com/documentation/usernotifications/sending-web-push-notifications-in-web-apps-and-browsers) (날짜 표기 없음), [RFC 8292](https://datatracker.ietf.org/doc/html/rfc8292) (2017-11)
- [공식·검색 요약] 알림 없는 푸시는 3회까지 허용되고, 넘으면 구독이 지워진다. 출처: [WebKit 커밋 "Enforce silent push quota"](https://webkit.googlesource.com/WebKit/+/108ccb442e40e9705d212e74c1f213e3b5a0ea05) (원문 미확인, 날짜 미확인). [사례] `waitUntil(showNotification())`을 빠뜨려 3~4회 뒤 구독이 끊긴 보고([dev.to](https://dev.to/progressier/how-to-fix-ios-push-subscriptions-being-terminated-after-3-notifications-39a7), 2023), 앱이 열려 있을 때 알림을 생략해 권한을 잃은 보고([Discourse meta](https://meta.discourse.org/t/ios-notifications-can-lose-permission-to-push-if-the-user-is-currently-active/290225), 2024). 그래서 `sw.js`는 어떤 경우에도 알림을 띄운다
- [사례] `sub`에 공백이나 꺾쇠가 든 `mailto: <…>`는 애플만 거부했다([Apple 포럼 725473](https://developer.apple.com/forums/thread/725473), 2023). 그래서 설정 검증에서 공백을 막는다. `https:` 형태가 애플에서 받아지는지는 사례로 확인하지 못했다. 문서상으로는 허용이다
- [사례] `notificationclick`의 `openWindow`·`navigate`가 루트로만 가거나 실패하는 버그가 있었다(WebKit 263687, 2023-10). 이후 "iOS 26.0에서 재현 안 됨, 둘 다 동작"이라는 답이 달렸다. 출처: [bugs.webkit.org 263687](https://bugs.webkit.org/show_bug.cgi?id=263687). 앱이 닫힌 상태에서 알림을 누르면 Done 버튼이 있는 화면이 뜬다는 보고도 있다([Apple 포럼 728436](https://developer.apple.com/forums/thread/728436), 2023~2024). `sw.js`는 navigate가 실패하면 openWindow로 넘어간다
- [공식] iOS 18.4부터 Declarative Web Push가 있다. `{"web_push":8030,"notification":{title, navigate…}}` 형식이고 `navigate`는 필수다. 서비스워커가 있으면 서비스워커가 알림을 고칠 수 있고, 서비스워커가 실패하면 선언된 내용이 대신 뜬다. 기존 서비스워커 방식도 그대로 동작한다. 출처: [WebKit 블로그 "Meet Declarative Web Push"](https://webkit.org/blog/16535/meet-declarative-web-push/) (2025-03-27). 이 회차의 페이로드가 이 형식이다
- [사례·보도] EU의 iOS 17.4 베타에서 홈 화면 웹앱을 없앴다가 정식판에서 되돌렸다([The Register](https://www.theregister.com/2024/03/02/apple_reverses_pwa_decision/), 2024-03-02). 한국 사용자와는 무관하다
- [사례] 홈 화면에 추가하면 매니페스트 `start_url`을 쓴다. 출처: [firt.dev PWA iOS 노트](https://firt.dev/notes/pwa-ios/) (갱신 2026-10-13, 11.3부터 지원, iOS 26부터 홈 화면 추가가 기본으로 웹앱), [Apple 포럼 825918](https://developer.apple.com/forums/thread/825918) (2026-05, DTS 답변), [GitLab 이슈 427560](https://gitlab.com/gitlab-org/gitlab/-/issues/427560) (2023)

### 3.2 Safari와 홈 화면 앱의 쿠키 분리
- [공식] iOS 17.2부터는 홈 화면에 추가하는 순간 그 사이트의 쿠키가 로그인 상태까지 포함해 웹앱으로 복사된다. localStorage 등 다른 저장소는 복사되지 않는다. 설치 뒤에는 Safari와 웹앱이 아무것도 공유하지 않는다. 출처: [WebKit "Features in Safari 17.2"](https://webkit.org/blog/14787/webkit-features-in-safari-17-2/) (2023-12-11), [WebKit Sonoma 웹앱 글](https://webkit.org/?p=14205) (2023-06-06)
- [사례] 그 전에는 WebKit이 "의도된 격리"라고 답했다([WebKit 181849](https://bugs.webkit.org/show_bug.cgi?id=181849), 2018). 17.2~17.4.1 홈 화면 앱에서 세션 쿠키가 무작위로 사라지는 회귀가 있었고, 17.5 베타에서는 재현되지 않았다([WebKit 272325](https://bugs.webkit.org/show_bug.cgi?id=272325), 2024-04)
- [사례] scope 밖이나 다른 출처로 이동하면 Done 버튼이 있는 앱 안 브라우저로 열린다(iOS 12부터, firt.dev). 그 브라우저에서 받은 쿠키가 홈 화면 앱으로 돌아온다는 공식 문서는 없다. 다른 출처를 거치는 OAuth 흐름이 깨진다는 보고는 오래 이어져 왔다([Apple 포럼 100407](https://developer.apple.com/forums/thread/100407) 2018, [649699](https://developer.apple.com/forums/thread/649699) 2020)

### 3.3 Cloudflare Access와 홈 화면 앱
- [공식] Access 로그인은 팀 도메인(`<team>.cloudflareaccess.com`)을 거쳐 `CF_Authorization` 쿠키를 받는다. 쿠키 설정에 관한 사실이다.
  - SameSite를 Strict로 두면 리디렉션이 반복될 수 있다
  - 바인딩 쿠키(`CF_Binding`)를 켜면 그 쿠키 없이 온 요청은 거부한다
  - PWA·모바일 앱에 대한 언급은 없다

  출처: [Cloudflare "Authorization cookie"](https://developers.cloudflare.com/cloudflare-one/identity/authorization-cookie/) (갱신 2026-11-17). "Eager redirect cookie"(새 앱 기본 켜짐)는 일부 브라우저에서 로그인이 반복될 수 있다고 적혀 있다([Cloudflare 변경 기록](https://developers.cloudflare.com/changelog/post/2026-08-03-eager-redirect-cookie-setting/), 2026-08-03)
- [사례] 홈 화면 앱 안에서 Access 로그인 화면이 비었다가 사라지며 실패했다는 보고(Immich 관련 Reddit 2024-06-27, 검색 요약)와, 로그인이 앱이 아닌 Safari·Chrome에서 끝나 앱으로 돌아오지 않는다는 보고([Home Assistant 커뮤니티](https://community.home-assistant.io/t/cloudflare-access-and-the-android-app/155372), [itch.io](https://itch.io/post/9238206), 날짜 미확인)가 있다. 공식 해결책은 찾지 못했다
- [추론] 결론. 홈 화면 앱 안에서 Access 로그인을 새로 하는 것은 안 될 가능성이 높다. Safari에서 로그인한 직후 홈 화면에 추가하면 17.2의 쿠키 복사로 처음 한 번은 될 수도 있다. 하지만 세션이 끝나면 앱 안에서 다시 로그인할 길이 없다. 그래서 기본 흐름을 일회용 코드(4장)로 한다. 코드 방식은 Access가 앱 안에서 되든 안 되든 똑같이 동작한다
- [공식] 같은 호스트 아래에서는 더 구체적인 경로의 Access 앱이 이기고, 부모 앱의 규칙은 상속되지 않는다. 그래서 `/admin/push/claim/`만 Bypass로 둘 수 있다. `/x/*`는 `/x` 자체를 포함하지 않으므로 둘 다 등록해야 하고, 쿼리 문자열로는 경로를 구분하지 못한다. 출처: [Cloudflare "Application paths"](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/app-paths/) (갱신 2026-04-17)
- [공식] Bypass는 Access 보호를 끄고 로그도 남기지 않는다. Service Auth는 토큰 헤더가 필요하다. 출처: [Cloudflare "Policies"](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/) (갱신 2026-11-17). [추론] 토큰을 앱 JS에 넣어야 하므로 이 용도에 맞지 않는다
- [공식] 무료 플랜의 속도 제한 규칙은 1개다. 집계·차단 시간은 10초로 고정이고 기준은 IP뿐이며, 메서드 조건은 Business 이상에서만 쓸 수 있다. 출처: [Cloudflare "Rate limiting rules"](https://developers.cloudflare.com/waf/rate-limiting-rules/) (갱신 2026-08-25). [추론] 걸어 두면 좋지만 주 방어는 오리진의 코드 규칙이다

## 4. 일회용 코드 등록 (Access가 홈 화면 앱에서 안 될 때의 대안이자 기본 흐름)

### 4.1 흐름
1. Safari(로그인된 상태)에서 `/admin/push/`를 열고 "등록 코드 발급"을 누른다. `ABCDE-FGHJK` 형식 10자 코드가 나오고, 10분 동안 1회만 쓸 수 있다. CLI `trendsit push code`로도 발급할 수 있다
2. 같은 Safari에서 `/admin/push/claim/`(Bypass)을 연다. 공유 → 홈 화면에 추가를 누르면, 이 화면의 매니페스트에 따라 홈 화면 앱의 시작 주소가 `/admin/push/claim/`이 된다
3. 홈 화면 앱을 열고 코드를 입력한 뒤 "알림 켜기"를 누른다. 권한 요청, 구독, POST가 이어지고 201이면 `/`로 넘어간다
4. 이후 앱을 열면 코드 입력 화면이 권한과 구독이 살아 있는지 확인하고 곧바로 `/`로 넘긴다. 사이트 전체가 scope 안이라 브리핑은 앱 안에서 읽는다

### 4.2 무차별 요청 방어 (Bypass 경로를 공개로 여는 대가)

| 위협 | 막는 방법 |
|---|---|
| 평소 요청 폭주 | 발급된 코드가 없으면 POST가 파일 하나만 읽고 404를 돌려준다. 본문 파싱도, 쓰기도 하지 않는다. 코드는 사용자가 발급한 직후 10분만 살아 있다 |
| 코드 추측 | 31자 알파벳 10자리(약 8×10^14가지)이고, 틀린 입력이 5번이면 코드가 사라진다. 성공 확률은 5/8×10^14로 무시할 수준이다. 비교는 상수 시간이고, 파일에는 해시만 남긴다 |
| 코드 고갈로 방해 | 남이 틀린 코드를 5번 넣으면 내 코드도 사라진다. 피해는 다시 발급하면 끝나는 정도다 |
| 구독 파일 오염 | 코드 없이는 쓸 수 없다. 구독은 최대 10개이고 형식을 검사한다 |
| 다른 사이트에서 보내는 요청(CSRF) | JSON Content-Type만 받고, Origin이 Host와 같아야 한다 |
| 큰 본문 | 4KB를 넘으면 413 |
| 끄기 | `PushApp(claim_enabled=False)`이면 claim 경로 전부 404. 터널 Access 앱에서 Bypass 앱을 지우면 경로 자체가 잠긴다 |
| 선택 | Cloudflare 무료 속도 제한 규칙 1개를 `/admin/push/claim/`에 건다(10초 창, IP 기준) |

등록이 끝나면 Bypass 앱을 꺼 두고, 기기를 새로 등록할 때만 켜는 운영도 가능하다. 다만 Bypass를 끄면 홈 화면 앱의 시작 화면도 Access 뒤로 들어간다. 그러면 앱을 열 때 로그인 화면이 뜰 수 있으므로 켜 두는 것을 권한다 [추론].

## 5. 사용자가 폰에서 할 순서 (메인이 6장을 끝낸 뒤)
1. 아이폰 iOS 16.4 이상인지 확인한다(설정 → 일반 → 정보). 18.4 이상이면 서비스워커가 실패해도 알림이 뜬다
2. Safari로 `https://trendsit.jiseop.com/admin/push/`를 열어 Access로 로그인한다(메일 코드)
3. "등록 코드 발급"을 누르고 코드를 기억한다(10분 안에 쓴다)
4. 같은 Safari에서 `https://trendsit.jiseop.com/admin/push/claim/`을 연다(관리 화면의 링크)
5. 공유 버튼 → 홈 화면에 추가 → 이름 "TrendsIT" → 추가
6. 홈 화면의 TrendsIT 아이콘으로 앱을 연다. 주소창이 없는 화면이어야 한다
7. 코드를 입력하고 "알림 켜기"를 누른 뒤, 권한 창에서 허용한다. "등록 완료"가 뜨고 브리핑으로 넘어간다
8. Safari의 `/admin/push/`(또는 맥에서 `trendsit push test`)에서 "시험 발송"을 누른다. 잠금 화면에 "이번 주 브리핑이 도착했습니다"(가장 최근 발행 주)가 오는지, 누르면 앱이 열리는지 본다
9. 앱을 완전히 닫고 시험 발송을 한 번 더 한다. 알림을 눌렀을 때 Done 화면이 뜨는지, 바로 페이지로 가는지 적어 둔다(3.1의 알려진 문제)
10. 알림이 안 오면 설정 → 알림 → TrendsIT이 허용인지, 집중 모드가 아닌지 확인한다. `/admin/push/`의 기기 목록에 `web.push.apple.com` 항목이 있는지도 본다

## 6. 메인이 실서비스에 붙일 때 할 일
1. 이 브랜치(`final-push`)를 병합한다. ops.yaml의 `push`는 꺼진 채로 둔다
2. `scripts/run_ops.sh`의 `uv sync --extra video --extra embed`에 `--extra push`를 더한다(실행 폴더에 pywebpush 설치). 이 회차에서는 손대지 않았다
3. 운영 맥에서 `uv run python -m trendsit push keygen`을 한 번 실행한다(`~/.config/trendsit/`에 생성, 값은 출력 안 됨). 키를 바꾸면 모든 구독이 무효가 된다
4. 레인 A 관리 서버(127.0.0.1, 포트는 A 설계. 8792는 지금 bake가 쓰는 중이라 겹친다)에 `PushApp(authorize=Access JWT 검증)`을 붙인다. 레인 A가 아직이면 임시로 `trendsit push serve --port <빈 포트>`로 띄울 수 있다. 다만 이 명령은 `authorize`가 없으므로 터널 + Access 뒤에서만 쓴다
5. 터널 `config.yml`에서 `trendsit.jiseop.com` 아래 `path: ^/admin/` 규칙을 그 포트로 보낸다(나머지는 지금처럼 8788)
6. Access 앱을 둘 만든다
   - `trendsit.jiseop.com/admin`, `trendsit.jiseop.com/admin/*`: 사용자 메일만 Allow
   - `trendsit.jiseop.com/admin/push/claim`, `/admin/push/claim/*`: Bypass
   - 실기기 시험 전에 브라우저로 확인한다: claim은 로그인 없이 열리고 `/admin/push/`는 로그인 화면이 떠야 한다
7. Cloudflare 캐시 확인: 지금 정적 파일이 `max-age=14400`, `cf-cache-status: HIT`로 캐시된다(favicon으로 실측). `sw.js`·`manifest.webmanifest`를 바꾼 뒤 최대 4시간 동안 옛것이 나갈 수 있으므로 Cache Rule로 두 파일을 캐시 제외(또는 배포 뒤 purge)한다. `/admin/*`은 `no-store`를 보낸다
8. 발행 사이트 재빌드(`publish --site-only` 또는 다음 nightly)로 `manifest.webmanifest`·`sw.js`·`icon-192.png`를 내보낸다. 운영 서버 `infra/trendsit_site_server.py`(homebrew python)는 `.webmanifest`를 `application/manifest+json`, `.js`를 `text/javascript`로 보낸다(실측)
9. 5장 순서대로 사용자 실기기 시험을 한다. 되면 ops.yaml `push.on_publish: true`, `on_nightly_failure: true`를 main에 작은 커밋으로 넣는다
10. 애플이 `sub: https://…`를 거부하면(403 BadJwtToken, `trendsit push test` 결과의 실패 줄) `vapid_subject`를 `mailto:<실제 주소>`로 바꾼다. 공개 저장소라 메일 주소가 드러나는 점은 사용자가 판단한다

## 7. 확인한 범위 [실측, 2026-11-30]

| 확인 | 결과 |
|---|---|
| 단위 테스트 `tests/test_push.py` 32개 | 통과. 구독 저장·삭제·중복·상한·형식, 코드(1회용·만료·5회·새 발급), 발송 호출 인자, 404·410 제거, 500·예외 유지, 키 없음·큰 페이로드, 기본 설정에서 발송 0, publish 성공 때만 발송, 훅이 터져도 발행·runs ok, nightly 실패 발송·성공 무발송, 요청 처리기 경로·보호·claim, 사이트 빌드에 PWA 파일, 공개 페이지 스크립트 0 |
| 실제 암호화 왕복(테스트 안) | pywebpush가 로컬 HTTP endpoint로 보낸 본문을 구독자 키로 복호화해 원문과 일치. VAPID JWT 서명을 공개키로 검증. `sub`·`aud`·TTL·Urgency·aes128gcm 헤더 확인 |
| 전체 테스트 | 888 통과, 2 건너뜀, 12 실패. 실패는 모두 `tests/test_llm_label.py`로, 작업 폴더에 커밋되지 않은 `eval/criteria/`가 worktree에 없어서다. 그 폴더를 잠시 복사해 넣으면 23개 모두 통과한다(이 변경과 무관) |
| ruff, check-config | 통과 |
| Firefox(Playwright) 전 구간 | 로컬 서버(`push serve --site`)에서 진행했다. 서비스워커 등록(scope `/`), 버튼 → 권한 → 구독(`updates.push.services.mozilla.com`), POST 201, 시험 발송(실제 Mozilla 푸시 서비스 경유), 서비스워커가 알림 "TrendsIT 시험 알림" 표시, 코드 발급 화면까지 확인했다 |
| Chromium(Playwright, 새 headless, 지속 프로필) 전 구간 | FCM endpoint로 구독 → 시험 발송 → 알림 표시. 이전 Firefox 구독은 브라우저를 닫은 뒤 푸시 서비스가 410을 돌려줘 자동 제거됐다("만료 제거 1건", 실제 404·410 경로). 기본 headless shell과 시크릿 컨텍스트에서는 Push를 쓸 수 없다 |
| Chromium CDP `deliverPushMessage` | 선언형, 평평한 형식, 깨진 JSON, 빈 본문, 다른 출처 navigate 다섯 가지 모두 알림이 떴다. 깨진·빈 본문은 "TrendsIT / 새 소식"으로, 다른 출처는 경로만 남겨 이 사이트 주소로 바뀌었다 |
| notificationclick | 브라우저 밖에서 가짜 `clients`로 `sw.js`를 돌렸다. 창이 없으면 openWindow, 있으면 navigate → focus, navigate가 실패하면 openWindow |
| 코드 등록(Firefox) | `/admin/push/claim/`에서 코드 입력 → 201 → `/`로 이동. 다시 열면 곧바로 `/`. 처음 띄운 Firefox 프로필의 첫 클릭은 30초 넘게 "등록 중"에 머물렀다(푸시 서비스 첫 연결로 추정, 다시 누르면 진행) |
| WebKit(Playwright) | PushManager·Notification이 없어 구독은 불가하다. 데스크톱 Playwright WebKit의 한계다. "이 브라우저는 알림 미지원" 표시와 390폭 화면만 확인했다 |

### 못 한 것
- 아이폰 실기기: 홈 화면 앱 설치, `start_url`, 권한, `web.push.apple.com` 수신, 알림 탭, Done 화면 동작
- 애플 푸시 서비스의 `sub: https://…` 수락 여부
- 실제 Cloudflare Access의 Bypass 하위 경로 우선순위, 홈 화면 앱 안 Access 로그인
- 실제 운영 ops(nightly·weekly)에서 훅이 도는 것. 실행 금지 범위라 가짜 실행기 테스트로만 확인했다
- 운영 서버로 내보낸 `sw.js` 갱신 시간(Cloudflare 캐시)

## 8. 미결
1. `vapid_subject`: `https://trendsit.jiseop.com`(기본)을 유지할지, 애플이 거부하면 `mailto:`로 바꿀지(공개 저장소에 메일 노출). 실기기 결과로 정한다
2. Bypass 앱을 상시 켜 둘지, 기기를 등록할 때만 켤지(4.2 끝). 권고는 상시 켜 두기
3. 수동 `trendsit publish --week`(손 발행)에도 알림을 보낼지. 지금은 ops weekly의 publish 성공만 보낸다
4. weekly 자체가 실패할 때(브리핑이 안 나올 때)도 알림을 보낼지. 지금은 nightly 실패만 보낸다
5. 실행 기록이 레인 A에서 `/admin/` 안으로 옮겨지면 nightly 실패 알림의 링크(`/runs/`)를 바꾼다
6. 관리·코드 화면의 디자인은 레인 A 시안에 맞춘다(지금은 최소 스타일)
