#!/bin/bash
# 주간 자동 갱신 (launchd 금요일 10:00). 순서는 docs/PLAN.md §6 을 따른다.
# 흐름: 작업 트리 확인 → 공식 자료 → 소식·고시·영상 → 실거래 → (월 첫 주) 지하철·학교 → 재구성 → 검증 → 커밋·발행·푸시 → 알림.
# 사용: scripts/weekly_update.sh [--dry-run]
#   --dry-run  계획한 단계만 출력하고 아무것도 실행하지 않는다(로그 파일도 만들지 않는다).
# 실패 규칙(PLAN §7):
#   - 소식·고시·영상·실거래·월간 단계가 실패하면 그 단계만 건너뛰고 기록한다.
#   - 공식 자료 엑셀 해석(zones)·재구성(build)·검증(verify)이 실패하면 이번 실행이 만든 변경을 되돌리고 알림 뒤 종료 1.
# 키(.env.local)는 이 스크립트가 읽지 않는다 — 각 파이프라인 모듈이 읽고, 여기서는 키 값을 출력하지 않는다.
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin"
# node·codex 는 nvm 아래에 있다 — launchd 는 셸 설정을 읽지 않으므로 가장 높은 버전의 bin 을 직접 넣는다
NVM_BIN=""
for d in "$HOME"/.nvm/versions/node/*/bin; do
  if [ -d "$d" ]; then NVM_BIN="$d"; fi
done
if [ -n "$NVM_BIN" ]; then export PATH="$NVM_BIN:$PATH"; fi

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    *) echo "알 수 없는 옵션: $arg" >&2; exit 2 ;;
  esac
done

TODAY="$(date +%Y-%m-%d)"
DAY_OF_MONTH="$((10#$(date +%d)))"
LOG_DIR="$HOME/Library/Logs/seoul-redev-progress"
LOG_FILE="$LOG_DIR/weekly-$TODAY.log"
CLAIMS_MD="research/claims-$TODAY.md"

# --dry-run: 실행 없이 계획만 보여 주고 끝낸다
if [ "$DRY_RUN" -eq 1 ]; then
  cat <<PLAN
[dry-run] 주간 갱신 계획 ($TODAY) — 아무것도 실행하지 않는다
  0. 작업 트리 확인: git status --porcelain 이 비어 있어야 실행 (아니면 건너뛰고 알림)
  1. 공식 자료: venv/bin/python -m pipeline.fetch
       · 「status: 내려받음」이 있으면 → venv/bin/python -m pipeline.zones (실패 시 되돌리고 종료 1)
  2. 소식·시보 고시·영상: venv/bin/python -m pipeline.collect --date $TODAY (실패해도 계속)
  3. 실거래: venv/bin/python -m pipeline.trades (기본 연도·캐시 기간은 모듈이 정한다, 실패해도 계속)
  4. 월간 (매월 1~7일만; 오늘 일 = $DAY_OF_MONTH → $( [ "$DAY_OF_MONTH" -le 7 ] && echo 실행 || echo 건너뜀 )):
       · venv/bin/python -m pipeline.subway --refresh
       · venv/bin/python -m pipeline.schools_fetch → venv/bin/python -m pipeline.schools
  5. 재구성: venv/bin/python -m pipeline.build (실패 시 되돌리고 종료 1)
  6. 검증: scripts/verify.sh py (실패 시 research/ data/ 되돌리고 알림, 종료 1)
  7. 커밋: git add data research → "chore: weekly update $TODAY" (변화 없으면 생략)
  8. 발행: scripts/publish_data.sh (data 브랜치) · origin 이 있으면 git push origin main, 없으면 생략
  9. 알림: "팩트체크할 주장 N건" ($CLAIMS_MD 의 표 행 수)
  로그: $LOG_FILE
PLAN
  exit 0
fi

mkdir -p "$LOG_DIR"
exec > >(tee -a "$LOG_FILE") 2>&1

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
# 사람이 봐야 할 일을 맥 알림으로 띄운다 (실패해도 무시한다)
notify() {
  osascript -e 'on run argv' \
    -e 'display notification (item 1 of argv) with title "seoul-redev-progress"' \
    -e 'end run' "$1" >/dev/null 2>&1 || true
}

# 오늘 claims 파일의 주장 행 수 — 머리글·구분선 뒤, 「## 고시」 절 앞의 표 행만 센다
claims_count() {
  if [ ! -f "$1" ]; then echo 0; return; fi
  awk '/^## /{exit} /^\| / && !/^\| 구역 \|/ && !/^\|---/ {n++} END{print n+0}' "$1"
}

# 1) 작업 트리: 커밋 안 된 변경(추적·미추적 모두)이 있으면 실행하지 않는다
if [ -n "$(git status --porcelain)" ]; then
  log "건너뜀: 커밋 안 된 변경이 있어 주간 갱신을 실행하지 않는다"
  notify "커밋 안 된 변경이 있어 주간 갱신을 건너뛰었다"
  exit 0
fi
log "시작: 주간 갱신 $TODAY (작업 트리 깨끗함)"

# 이번 실행은 깨끗한 트리에서 시작하므로, research/ · data/ 의 변경과 새 파일은 모두 이번 실행이 만든 것이다
revert_run() {
  log "되돌리기: 이번 실행이 만든 research/ · data/ 변경을 원래대로 돌린다"
  git checkout -- research data >/dev/null 2>&1 || true
  git clean -fdq -- research data >/dev/null 2>&1 || true
}

on_error() {
  trap - ERR
  log "중단: 예기치 않은 오류 — 이번 실행의 변경을 되돌린다"
  revert_run
  notify "주간 갱신 중단 — 변경을 되돌렸다. 로그 확인 필요"
  exit 1
}
trap on_error ERR

# 2) 공식 자료: 판 확인 · 내려받기. 실패해도 캐시로 이어간다.
FETCH_OUT="$(mktemp)"
FETCH_RC=0
venv/bin/python -m pipeline.fetch > "$FETCH_OUT" 2>&1 || FETCH_RC=$?
cat "$FETCH_OUT"
if [ "$FETCH_RC" -ne 0 ]; then
  log "2 공식 자료: 일부 실패(종료 $FETCH_RC) — 캐시에 있는 판으로 이어간다"
fi
# fetch 는 자료마다 「<키>: 내려받음 — ...」 또는 「<키>: 변경 없음 — ...」을 낸다. 엑셀(status)이 새로 받아졌을 때만 구역 표를 다시 만든다.
if grep -q '^status: 내려받음' "$FETCH_OUT"; then
  if venv/bin/python -m pipeline.zones; then
    log "2 공식 자료: 새 추진현황 판으로 구역 표를 다시 만들었다"
  else
    rm -f -- "$FETCH_OUT"
    log "2 공식 자료: 구역 표 생성 실패 — 엑셀 머리글이 바뀌었을 수 있다. 되돌리고 멈춘다"
    revert_run
    notify "추진현황 엑셀 해석 실패 — 확인 필요 (변경 되돌림)"
    exit 1
  fi
else
  log "2 공식 자료: 새 판 없음"
fi
rm -f -- "$FETCH_OUT"

# 3) 소식 · 시보 고시 · 영상 수집. 실패하면 그 단계만 건너뛰고 있는 파일로 이어간다.
COLLECT_FAILED=0
if venv/bin/python -m pipeline.collect --date "$TODAY"; then
  log "3 소식·고시·영상: 완료"
else
  COLLECT_FAILED=1
  log "3 소식·고시·영상: 실패 — 있는 파일로 이어간다 (주장 목록은 있는 자료로 다시 만들어진다)"
fi

# 4) 실거래: 기본 연도 · 캐시 기간은 pipeline.trades 가 정한다(올해 6일, 작년 31일 지나면 다시 받음).
#    실패(키 없음 · 한도 초과 등)하면 이전 요약을 그대로 둔다(N9).
if venv/bin/python -m pipeline.trades; then
  log "4 실거래: 완료"
else
  log "4 실거래: 실패 — 이전 요약을 유지하고 이어간다"
fi

# 5) 월간 확인: 매월 1~7일 금요일에만 지하철(OSM)·학교 위치 판을 다시 본다
if [ "$DAY_OF_MONTH" -le 7 ]; then
  if venv/bin/python -m pipeline.subway --refresh; then
    log "5 지하철: 확인 완료"
  else
    log "5 지하철: 실패 — 이전 판 유지"
  fi
  if venv/bin/python -m pipeline.schools_fetch && venv/bin/python -m pipeline.schools; then
    log "5 학교: 확인 완료"
  else
    log "5 학교: 실패 — 이전 판 유지"
  fi
else
  log "5 월간 확인: 매월 첫 주가 아니라 건너뛴다"
fi

# 6) 재구성 — 실패하면 되돌리고 끝낸다
if ! venv/bin/python -m pipeline.build; then
  log "6 재구성: 실패 — 되돌리고 멈춘다"
  revert_run
  notify "주간 재구성 실패 — 변경 되돌림, 확인 필요"
  exit 1
fi
log "6 재구성: 완료"

# 7) 검증 — 실패하면 되돌리고 알림
VERIFY_LOG="$(mktemp)"
if scripts/verify.sh py > "$VERIFY_LOG" 2>&1; then
  log "7 검증: 통과"
  rm -f -- "$VERIFY_LOG"
else
  log "7 검증: 실패 — 마지막 출력은 다음과 같다"
  tail -n 30 "$VERIFY_LOG"
  rm -f -- "$VERIFY_LOG"
  revert_run
  notify "주간 검증 실패 — 변경 되돌림, 확인 필요"
  exit 1
fi

# 8) 커밋 · 발행 · 푸시 (검증을 통과한 변경만)
git add -- data research
if git diff --cached --quiet; then
  log "8 커밋: 변화 없음"
else
  git commit -q -m "chore: weekly update $TODAY" \
    -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
  log "8 커밋: 완료"
fi

if ! scripts/publish_data.sh; then
  log "8 data 발행: 실패 — 커밋은 로컬에 남아 있다"
  notify "data 브랜치 발행 실패 — 확인 필요"
  exit 1
fi

if git remote get-url origin >/dev/null 2>&1; then
  if ! git push origin main; then
    log "8 푸시: main 실패 — 커밋은 로컬에 남아 있다"
    notify "git push 실패 — 로컬 커밋은 남아 있다"
    exit 1
  fi
  log "8 푸시: main 완료"
else
  log "8 원격 없음: 푸시 생략"
fi

# 9) 알림: 팩트체크할 주장 수
N_CLAIMS="$(claims_count "$CLAIMS_MD")"
MSG="팩트체크할 주장 ${N_CLAIMS}건"
if [ "$COLLECT_FAILED" -eq 1 ]; then
  MSG="$MSG (소식·영상 수집 실패 — 로그 확인)"
fi
log "9 알림: $MSG"
notify "$MSG"
log "완료: 주간 갱신 $TODAY"
