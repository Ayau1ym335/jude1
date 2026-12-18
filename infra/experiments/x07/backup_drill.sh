#!/usr/bin/env bash
# XC-EXP-07 (X-07) backup and restore drill (IDR-07: separate daily encrypted Storage backup
# with restic to a different provider/account). Run only against a SCRATCH project.
#
#   bash infra/experiments/x07/backup_drill.sh OUT_DIR
#
# Needs, besides the X07_* variables of probe.py: restic on PATH, RESTIC_REPOSITORY (a repository
# at a DIFFERENT provider or account than the Supabase project) and RESTIC_PASSWORD_FILE.
# Steps, timed into OUT_DIR/drill.csv:
#   1. export   every object of the scratch bucket to OUT_DIR/export/<sha[:2]>/<sha>
#   2. backup   restic backup of that directory (encrypted by restic)
#   3. restore  restic restore of the latest snapshot to OUT_DIR/restore
#   4. verify   each restored file's SHA-256 equals its name (the content address)
set -euo pipefail
OUT="${1:?usage: backup_drill.sh OUT_DIR}"
: "${RESTIC_REPOSITORY:?set RESTIC_REPOSITORY (another provider/account)}"
: "${RESTIC_PASSWORD_FILE:?set RESTIC_PASSWORD_FILE}"
command -v restic >/dev/null || { echo "x07: restic is not installed"; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$OUT"
echo "step,seconds,detail" > "$OUT/drill.csv"
step() {  # step NAME CMD...: time one step into drill.csv
  local name="$1"; shift
  local start end
  start=$(date +%s.%N)
  "$@"
  end=$(date +%s.%N)
  echo "$name,$(echo "$end - $start" | bc),ok" >> "$OUT/drill.csv"
}
step export uv run python "$HERE/probe.py" export "$OUT/export"
restic snapshots >/dev/null 2>&1 || restic init
step backup restic backup --quiet "$OUT/export"
rm -rf "$OUT/restore"
step restore restic restore latest --target "$OUT/restore" --quiet
total=0 bad=0
while IFS= read -r -d '' f; do
  total=$((total + 1))
  [ "$(sha256sum "$f" | cut -d' ' -f1)" = "$(basename "$f")" ] || bad=$((bad + 1))
done < <(find "$OUT/restore" -type f -print0)
echo "verify,0,objects=$total mismatched=$bad" >> "$OUT/drill.csv"
echo "x07 drill: $total objects restored, $bad with a wrong SHA-256"
[ "$bad" -eq 0 ] && [ "$total" -gt 0 ]
