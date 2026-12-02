"""공개 사이트를 Cloudflare에 올리기(PAGES_운영.md): deploy_pages.sh의 실패·건너뜀 종료 코드, run_ops.sh가 올리기 결과와 무관하게 ops 종료 코드를 지키는지.
네트워크를 쓰지 않는다(npx·git·uv·launchctl은 가짜)."""

import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "scripts" / "deploy_pages.sh"
RUN_OPS = ROOT / "scripts" / "run_ops.sh"
CFG = ROOT / "ops" / "site-worker" / "wrangler.jsonc"


def _exe(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _repo(tmp: Path, site_files=("index.html", "404.html", "about/index.html", "manifest.webmanifest")) -> Path:
    """deploy_pages.sh가 보는 저장소 모양: scripts/, ops/site-worker/, site/."""
    r = tmp / "repo"
    (r / "scripts").mkdir(parents=True)
    shutil.copy(DEPLOY, r / "scripts" / "deploy_pages.sh")
    (r / "ops" / "site-worker").mkdir(parents=True)
    shutil.copy(CFG, r / "ops" / "site-worker" / "wrangler.jsonc")
    for f in site_files:
        (r / "site" / f).parent.mkdir(parents=True, exist_ok=True)
        (r / "site" / f).write_text("x")
    return r


def _conf(tmp: Path, npx_body: str) -> Path:
    bin_ = tmp / "bin"
    bin_.mkdir()
    _exe(bin_ / "npx", npx_body)
    tok = tmp / "token"
    tok.write_text("SECRET-TOKEN-VALUE")
    c = tmp / "pages.env"
    c.write_text(f"CLOUDFLARE_ACCOUNT_ID=acct\nNODE_BIN={bin_}\nCF_TOKEN_FILE={tok}\n")
    return c


def _deploy(repo: Path, conf: Path | str, **env) -> subprocess.CompletedProcess:
    e = {**os.environ, "TRENDSIT_PAGES_CONF": str(conf), **env}
    return subprocess.run(["bash", str(repo / "scripts" / "deploy_pages.sh")], capture_output=True, text=True, env=e, timeout=60)


def test_config_has_no_routes_and_no_public_duplicate():
    """라우트는 API로만(배포가 되돌린 라우트를 되살리지 않게), workers.dev 주소는 끔(같은 사이트의 두 번째 주소 없음)."""
    cfg = json.loads(re.sub(r"^\s*//.*$", "", CFG.read_text(), flags=re.M))
    assert "routes" not in cfg and "route" not in cfg
    assert cfg["workers_dev"] is False and cfg["preview_urls"] is False
    assert cfg["assets"]["not_found_handling"] == "404-page" and "main" not in cfg  # 코드 없는 정적 자산 Worker


def test_wrangler_version_pinned_and_token_only_in_env():
    s = DEPLOY.read_text()
    assert re.search(r"^WRANGLER=wrangler@\d+\.\d+\.\d+ ", s, re.M)
    assert 'CLOUDFLARE_API_TOKEN="$(cat "$token_file")"' in s
    assert "echo \"$CLOUDFLARE_API_TOKEN" not in s and "set -x" not in s


def test_no_config_skips_with_2(tmp_path):
    r = _deploy(_repo(tmp_path), tmp_path / "없음.env")
    assert r.returncode == 2 and "건너뜀" in r.stdout


def test_missing_site_file_refuses_upload(tmp_path):
    """빈·깨진 site/를 올려 공개 사이트를 지우지 않는다: npx를 부르지도 않는다."""
    repo = _repo(tmp_path, site_files=("index.html",))
    called = tmp_path / "called"
    r = _deploy(repo, _conf(tmp_path, f"touch {called}\n"))
    assert r.returncode == 1 and "404.html 없음" in r.stdout and not called.exists()


def test_success_and_failure_one_line_without_token(tmp_path):
    repo = _repo(tmp_path)
    ok = _deploy(repo, _conf(tmp_path, 'echo "args: $*"; echo "Current Version ID: 1234-abcd"\n'))
    assert ok.returncode == 0 and ok.stdout.strip() == "사이트 올림 (Current Version ID: 1234-abcd)"
    log = (repo / "data" / "logs" / "ops" / "pages-deploy.log").read_text()
    assert "deploy --config" in log and f"--assets {(repo / 'site').resolve()}" in log
    shutil.rmtree(tmp_path / "bin")
    bad = _deploy(repo, _conf(tmp_path, 'echo "token=$CLOUDFLARE_API_TOKEN"; echo "✘ [ERROR] 실패 이유"; exit 1\n'))
    assert bad.returncode == 1 and bad.stdout.count("\n") == 1
    assert "실패 이유" in bad.stdout and "SECRET-TOKEN-VALUE" not in bad.stdout


def test_timeout_fails(tmp_path):
    r = _deploy(_repo(tmp_path), _conf(tmp_path, "sleep 30\n"), TRENDSIT_PAGES_TIMEOUT="2")
    assert r.returncode == 1 and "시간 초과" in r.stdout


def test_run_ops_keeps_ops_exit_code_and_logs_deploy(tmp_path):
    """올리기가 실패해도 run_ops 종료 코드는 ops의 것. 결과 한 줄이 ops 로그에 남고, 관리 서버 다시 시작 뒤에 돈다."""
    r = tmp_path / "run"
    (r / "scripts").mkdir(parents=True)
    shutil.copy(RUN_OPS, r / "scripts" / "run_ops.sh")
    _exe(r / "scripts" / "deploy_pages.sh", 'echo "사이트 올리기 실패: 가짜"; exit 1\n')
    b = tmp_path / "bin"
    b.mkdir()
    _exe(b / "git", 'case "$1" in rev-parse) [ "$2" = --abbrev-ref ] && echo main || echo abc123;; esac; exit 0\n')
    _exe(b / "uv", '[ "$1" = run ] && exit 7; exit 0\n')  # ops 종료 코드 7
    _exe(b / "launchctl", "exit 1\n")  # 관리 서버 미등록
    e = {**os.environ, "PATH": f"{b}:{os.environ['PATH']}"}
    p = subprocess.run(["bash", str(r / "scripts" / "run_ops.sh"), "nightly"], capture_output=True, text=True, env=e, timeout=60)
    assert p.returncode == 7
    log = next((r / "data" / "logs" / "ops").glob("*-nightly.log")).read_text()
    assert "사이트 올리기 실패: 가짜" in log
    s = RUN_OPS.read_text()
    tail = s[s.index('uv run python -m trendsit ops "$job" &'):]
    assert tail.index("restart_admin") < tail.index("deploy_site") < tail.index('exit "$code"')
