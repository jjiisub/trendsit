#!/bin/bash
# 공개 사이트(site/)를 Cloudflare에 올린다(Worker `trendsit-site`의 정적 자산, ops/site-worker/wrangler.jsonc). 문서: docs/handoff/PAGES_운영.md
# 사용: bash scripts/deploy_pages.sh   (run_ops.sh가 nightly·weekly 끝에 부른다. publish를 손으로 돌렸으면 그 뒤에 한 번)
# 출력은 결과 한 줄(wrangler 전체 출력은 data/logs/ops/pages-deploy.log). 종료 코드: 0 올림, 1 실패, 2 설정 파일 없음(건너뜀)
# 실패해도 Cloudflare는 마지막으로 올린 판을 계속 낸다. 다음 실행이 site/ 전체를 다시 올리므로 따로 재시도하지 않는다
set -u
cd "$(dirname "$0")/.." || exit 1
WRANGLER=wrangler@4.170.0   # 버전 고정. 바꿀 때는 미리 손으로 한 번 올려 볼 것
TIMEOUT_SEC=${TRENDSIT_PAGES_TIMEOUT:-600}   # 첫 실행은 npx가 wrangler를 내려받는다(1분 안팎)
conf=${TRENDSIT_PAGES_CONF:-$HOME/.config/trendsit/pages.env}   # 계정 id·node 경로(저장소 밖, 저장소가 공개라서)

if [ ! -f "$conf" ]; then
  echo "사이트 올리기 건너뜀: 설정 없음 ($conf)"
  exit 2
fi
# shellcheck disable=SC1090
. "$conf"   # CLOUDFLARE_ACCOUNT_ID, NODE_BIN(npx가 있는 폴더), CF_TOKEN_FILE(선택)
token_file=${CF_TOKEN_FILE:-$HOME/.cloudflared/api-token}
site=$(cd site/ 2>/dev/null && pwd -P)   # 실행 폴더의 site는 작업 폴더로 가는 링크
# 빈 사이트나 깨진 빌드를 올려 공개 사이트를 지우지 않게: 꼭 있어야 하는 파일이 없으면 올리지 않는다
for f in index.html 404.html about/index.html manifest.webmanifest; do
  if [ -z "$site" ] || [ ! -s "$site/$f" ]; then
    echo "사이트 올리기 실패: site/$f 없음(올리지 않음)"
    exit 1
  fi
done
if [ -z "${CLOUDFLARE_ACCOUNT_ID:-}" ] || [ ! -r "$token_file" ]; then
  echo "사이트 올리기 실패: 계정 id 또는 토큰 파일 없음"
  exit 1
fi
export PATH="${NODE_BIN:+$NODE_BIN:}$PATH"
mkdir -p data/logs/ops
out=data/logs/ops/pages-deploy.log
work=$(mktemp -d) || exit 1   # wrangler가 현재 폴더에 .wrangler/를 만든다: 저장소 밖에서 돌린다
cfg="$PWD/ops/site-worker/wrangler.jsonc"
# 토큰은 이 명령의 환경 변수로만 넘긴다(출력·로그에 남기지 않음)
(cd "$work" && CLOUDFLARE_API_TOKEN="$(cat "$token_file")" CLOUDFLARE_ACCOUNT_ID="$CLOUDFLARE_ACCOUNT_ID" \
  WRANGLER_SEND_METRICS=false exec npx -y "$WRANGLER" deploy --config "$cfg" --assets "$site") >"$out" 2>&1 &
pid=$!
waited=0
while kill -0 "$pid" 2>/dev/null && [ "$waited" -lt "$TIMEOUT_SEC" ]; do sleep 1; waited=$((waited + 1)); done
kill -0 "$pid" 2>/dev/null && { kill -TERM "$pid" 2>/dev/null; echo "시간 초과: ${TIMEOUT_SEC}초" >>"$out"; }
wait "$pid"; code=$?
rm -rf "$work"
if [ "$code" = 0 ]; then
  ver=$(grep -o 'Current Version ID: [0-9a-f-]*' "$out" | tail -1)
  echo "사이트 올림 (${ver:-버전 id 못 읽음})"
  exit 0
fi
# 첫 오류 줄(없으면 마지막 줄). 오류 문구에 토큰 값은 나오지 않지만 'token'이 든 줄은 빼고 고른다
last=$( { grep -m1 'ERROR\|시간 초과' "$out" || grep -v '^[[:space:]]*$' "$out" | tail -1; } | grep -iv 'token' | sed 's/\x1b\[[0-9;]*m//g' | cut -c1-200)
echo "사이트 올리기 실패: 종료 코드 $code: $last"
exit 1
