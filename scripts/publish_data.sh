#!/usr/bin/env bash
# 실거래 출력(data/trades_index.json · data/trades/*.json)을 data 브랜치 커밋 하나로 만든다.
# 임시 인덱스로 트리를 만들어 작업 트리와 main 인덱스는 건드리지 않는다.
# 부모 없는 커밋 하나를 refs/heads/data 에 덮어쓴다. origin 이 없으면 푸시는 건너뛴다.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

INDEX="data/trades_index.json"
ZONE_DIR="data/trades"
if [ ! -f "$INDEX" ] || [ ! -d "$ZONE_DIR" ]; then
  echo "[publish] $INDEX 또는 $ZONE_DIR 이 없다 — 먼저 venv/bin/python -m pipeline.trades --offline"
  exit 1
fi

PY="$ROOT/venv/bin/python"
[ -x "$PY" ] || PY="python3"
AS_OF="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["as_of"])' "$INDEX")"
GENERATED="$(date +%Y-%m-%d)"

TMPD="$(mktemp -d)"
trap 'rm -rf "$TMPD"' EXIT
META="$TMPD/meta.json"
printf '{"as_of":"%s","generated":"%s"}\n' "$AS_OF" "$GENERATED" > "$META"

# index-info 목록: "100644 <blob>\t<경로>" 한 줄씩
LIST="$TMPD/list"
add() { # 파일 하나를 blob 으로 쓰고 목록에 넣는다
  printf '100644 %s\t%s\n' "$(git hash-object -w "$1")" "$2" >> "$LIST"
}
add "$INDEX" "trades_index.json"
add "$META" "meta.json"
for f in "$ZONE_DIR"/*.json; do
  add "$f" "trades/$(basename "$f")"
done

NEW_TREE="$(
  export GIT_INDEX_FILE="$TMPD/index"
  git read-tree --empty
  git update-index --index-info < "$LIST"
  git write-tree
)"
TREE_BYTES="$(git ls-tree -r -l "$NEW_TREE" | awk '{s+=$4} END{print s+0}')"
OLD_TREE="$(git rev-parse -q --verify 'refs/heads/data^{tree}' 2>/dev/null || true)"
if [ "$NEW_TREE" = "$OLD_TREE" ]; then
  echo "[publish] data 변화 없음 — 직전 data 커밋 유지 ($(git rev-parse --short refs/heads/data))"
else
  COMMIT="$(git commit-tree "$NEW_TREE" -m "data: trades snapshot $AS_OF")"
  git update-ref refs/heads/data "$COMMIT"
  echo "[publish] data 커밋 생성 $(git rev-parse --short "$COMMIT")"
fi
echo "[publish] tree $NEW_TREE · 내용 $TREE_BYTES 바이트 · 파일 $(git ls-tree -r "$NEW_TREE" | wc -l | tr -d ' ')개"

if git remote get-url origin >/dev/null 2>&1; then
  git push --force origin refs/heads/data:refs/heads/data
  echo "[publish] data 푸시 완료"
else
  echo "[publish] origin 리모트 없음 — 푸시 건너뜀"
fi
