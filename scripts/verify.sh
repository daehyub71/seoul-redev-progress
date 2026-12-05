#!/usr/bin/env bash
# 결정적 검증 스크립트. 단계마다 한 줄 요약만 내고, 실패하면 출력 끝 30줄을 덧붙인다.
# 사용법: scripts/verify.sh [py|web|all]   (기본 py)
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1
VENV_BIN="$ROOT/venv/bin"
TARGET="${1:-py}"
FAIL=0
LOG_DIR="$(mktemp -d "${TMPDIR:-/tmp}/verify.XXXXXX")"
trap 'rm -rf "$LOG_DIR"' EXIT

# step <이름> <명령...> : 출력은 로그 파일에만 쌓고, 한 줄 요약을 낸다.
step() {
  local name="$1"
  shift
  local log="$LOG_DIR/$name.log"
  if "$@" >"$log" 2>&1; then
    echo "[$name] OK"
  else
    FAIL=1
    echo "[$name] FAIL — 마지막 5줄"
    tail -n 5 "$log" | sed 's/^/    /'
    echo "[$name] 출력 끝 30줄"
    tail -n 30 "$log" | sed 's/^/    /'
  fi
}

run_py() {
  if [ ! -x "$VENV_BIN/ruff" ]; then
    echo "[py] FAIL — venv 없음 (venv/bin/pip install -r requirements-dev.txt)"
    FAIL=1
    return
  fi
  step ruff "$VENV_BIN/ruff" check .
  step mypy "$VENV_BIN/mypy"
  step pytest "$VENV_BIN/pytest" -q
  if [ -f "$HOME/.cache/seoul-redev-progress/raw/versions.json" ]; then
    step data "$VENV_BIN/python" -m pipeline.build --check
  else
    echo "[data] SKIP (원본 캐시 없음)"
  fi
  if [ -n "$(ls -A "$HOME/.cache/seoul-redev-progress/trades" 2>/dev/null)" ]; then
    step trades "$VENV_BIN/python" -m pipeline.trades --offline --check
  else
    echo "[trades] SKIP (실거래 캐시 없음)"
  fi
}

# web/ 에서 npm 을 실행한다 (프로젝트 루트에서만 설치·실행 — 워크스페이스 루트 오설치 방지)
web_npm() {
  (cd "$ROOT/web" && npm "$@")
}

run_web() {
  if [ ! -d "$ROOT/web" ]; then
    echo "[web] SKIP (web/ 없음)"
    return
  fi
  if [ ! -d "$ROOT/web/node_modules" ]; then
    echo "[web] FAIL — node_modules 없음 (cd web && npm install)"
    FAIL=1
    return
  fi
  step web-lint web_npm run lint
  step web-typecheck web_npm run typecheck
  step web-test web_npm test --silent
  # 빌드는 실거래·철도·공매 자료를 받으므로 네트워크가 필요하다
  step web-build web_npm run build
}

case "$TARGET" in
  py) run_py ;;
  web) run_web ;;
  all) run_py; run_web ;;
  *) echo "알 수 없는 대상: $TARGET (py|web|all)"; exit 2 ;;
esac

exit "$FAIL"
