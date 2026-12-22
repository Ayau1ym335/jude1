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
#   4. verify   the restored files are byte for byte the exported ones (SHA-256 multiset);
#               also counted: objects whose SHA-256 is their name (content address). The
#               probe overwrites some objects on purpose, so those are not a backup fault.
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
  echo "$name,$(awk -v a="$start" -v b="$end" 'BEGIN { printf "%.3f", b - a }'),ok" \
    >> "$OUT/drill.csv"
}
step export uv run python "$HERE/probe.py" export "$OUT/export"
restic snapshots >/dev/null 2>&1 || restic init
step backup restic backup --quiet "$OUT/export"
rm -rf "$OUT/restore"
# Restore the exported folder only (snapshot subfolder syntax), not its absolute parents:
# on Windows restic cannot set the timestamps of e.g. C:\Users and then exits non-zero.
snap=$(restic snapshots latest --json | python -c "$(cat <<'PY'
import json, re, sys
path = json.load(sys.stdin)[0]['paths'][0].replace(chr(92), '/')
print(re.sub(r'^([A-Za-z]):', r'/\1', path))
PY
)")
step restore restic restore "latest:$snap" --target "$OUT/restore" --quiet
shas() { find "$1" -type f -print0 | xargs -0 -r sha256sum | awk '{ print $1 }' | sort; }
exported=$(shas "$OUT/export" | grep -c . || true)
total=$(shas "$OUT/restore" | grep -c . || true)
bad=$(diff <(shas "$OUT/export") <(shas "$OUT/restore") | grep -c '^[<>]' || true)
addressed=0
while IFS= read -r -d '' f; do
  [ "$(sha256sum "$f" | cut -d' ' -f1)" = "$(basename "$f")" ] && addressed=$((addressed + 1))
done < <(find "$OUT/export" -type f -print0)
echo "verify,0,exported=$exported restored=$total differing=$bad content_addressed=$addressed" \
  >> "$OUT/drill.csv"
echo "x07 drill: $exported exported, $total restored, $bad differing"
[ "$bad" -eq 0 ] && [ "$total" -eq "$exported" ] && [ "$total" -gt 0 ]
