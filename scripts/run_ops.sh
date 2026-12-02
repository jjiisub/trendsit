#!/bin/bash
# launchd가 부르는 래퍼. 사용: run_ops.sh <nightly|weekly>. 종료 코드는 `trendsit ops`의 것(0 성공, 1 실패, 3 못 돌림)
set -u
job=${1:?사용: run_ops.sh <nightly|weekly>}
cd "$(dirname "$0")/.." || exit 3
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"  # launchd의 기본 PATH에는 uv가 없음(이미 PATH에 있으면 그것이 먼저)
log_dir=data/logs/ops
mkdir -p "$log_dir"
log="$log_dir/$(date +%F)-$job.log"
say() { echo "== $(date '+%F %T %z') $*" >>"$log"; }

branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null)
if [ "$branch" != "main" ]; then
  say "실행 폴더가 main 아님 ($branch): 실행하지 않음"
  echo "실행 폴더가 main 아님 ($branch)" >&2
  exit 3
fi
# 다른 ops 실행이 잠금을 쥐고 있으면 그 실행이 쓰는 코드·환경을 바꾸지 않는다(pull·sync 건너뜀). ops가 잠금 대기나 종료 코드 3을 처리
mkdir -p data/locks
if python3 -c 'import fcntl, sys
f = open(sys.argv[1], "a")
try:
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(1)' data/locks/ops.lock; [ $? = 1 ]; then
  say "ops 잠금 사용 중: git pull·uv sync 건너뜀"
else
  # 실패해도 기존 코드로 계속하되, ops가 runs 행(note, summary_json.pull_failed)에 남기게 환경 변수로 알린다. 서버가 멈춰도 60초 뒤 포기
  # 실행 폴더는 배포 전용이라 로컬 변경을 만들지 않는다: fetch 뒤 origin/main으로 하드 리셋(머지 대신). data·site는 .gitignore라 보존
  if ! { GIT_HTTP_LOW_SPEED_LIMIT=1000 GIT_HTTP_LOW_SPEED_TIME=60 git fetch origin main && git reset --hard origin/main; } >>"$log" 2>&1; then
    say "git 동기화 실패: 기존 코드로 계속"
    export TRENDSIT_PULL_FAILED=1
  fi
  # 정확 동기화라 지정하지 않은 묶음을 지운다: 영상(video), 임베딩 필터(embed), 알림(push), 관리 서버(admin) 모두
  uv sync --extra video --extra embed --extra push --extra admin >>"$log" 2>&1 || say "uv sync 실패: 기존 환경으로 계속"
fi
say "ops $job 시작 ($(git rev-parse --short HEAD))"
# 끝나면 관리 서버를 다시 시작해 방금 받은 코드로 돌게 한다(실행 폴더는 위에서 reset --hard). 성공·실패와 무관,
# 서비스가 등록돼 있을 때만, 실패해도 종료 코드는 ops의 것 그대로(ADMIN_운영.md)
restart_admin() {
  local svc="gui/$(id -u)/com.jiseop.trendsit-admin"
  launchctl print "$svc" >/dev/null 2>&1 || return 0
  if launchctl kickstart -k "$svc" >>"$log" 2>&1; then say "관리 서버 다시 시작"; else say "관리 서버 다시 시작 실패(무시)"; fi
}
# 끝나면 site/를 Cloudflare에 올린다(공개 사이트는 집 맥이 아니라 Cloudflare가 냄, PAGES_운영.md). 성공·실패와 무관, 매번 전체를 올리므로
# 실패하면 다음 실행이 다시 올린다. 결과는 로그에 한 줄, 실패해도 종료 코드는 ops의 것 그대로
deploy_site() {
  local res
  res=$(bash scripts/deploy_pages.sh 2>&1 | tail -1)
  say "${res:-사이트 올리기: 출력 없음}"
}
# exec 대신 기다린 뒤 다시 시작: launchd의 SIGTERM은 ops에 넘긴다(uv run은 신호를 자식에 전달함). 종료 코드와 단계 기록은 ops 로그·runs 행에 남음
uv run python -m trendsit ops "$job" &
pid=$!
trap 'kill -TERM "$pid" 2>/dev/null' TERM INT
wait "$pid"; code=$?
if kill -0 "$pid" 2>/dev/null; then wait "$pid"; code=$?; fi  # 신호로 wait가 먼저 끝났으면 ops가 끝날 때까지 한 번 더
restart_admin
deploy_site
exit "$code"
