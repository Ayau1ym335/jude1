#!/usr/bin/env bash
# XC-EXP-BM01 runner. Usage: run.sh <image> <out_dir> [runs=20]
# Every (input, op) pair in a fresh process inside one read-only, network-less container;
# writes series.jsonl, env.json, results.csv and summary.json.
set -euo pipefail

IMAGE="$1"
OUT="$2"
RUNS="${3:-20}"
PY="${PYTHON:-python3}"
mkdir -p "$OUT"

# MSYS_NO_PATHCONV: stops Git Bash on Windows rewriting /tmp (no-op on Linux)
MSYS_NO_PATHCONV=1 docker run --rm --platform linux/amd64 --network none --read-only \
  --tmpfs /tmp:rw,exec,size=512m "$IMAGE" series "$RUNS" > "$OUT/series.jsonl"

image_id=$(docker image inspect --format '{{.Id}}' "$IMAGE")
cpu_model=$(MSYS_NO_PATHCONV=1 docker run --rm --platform linux/amd64 --entrypoint sh "$IMAGE" -c \
  "grep -m1 'model name' /proc/cpuinfo | cut -d: -f2- | sed 's/^ //'")
versions=$(MSYS_NO_PATHCONV=1 docker run --rm --platform linux/amd64 --entrypoint python "$IMAGE" -c \
  "import importlib.metadata as m, json, platform; print(json.dumps({'python': platform.python_version(), **{p: m.version(p) for p in ('numpy','numba','llvmlite','jsonschema')}}))")
docker info --format '{"docker_os":"{{.OperatingSystem}}","kernel":"{{.KernelVersion}}","ncpu":{{.NCPU}},"mem_bytes":{{.MemTotal}},"arch":"{{.Architecture}}"}' > "$OUT/docker_info.json"
"$PY" - "$OUT" "$image_id" "$cpu_model" "$versions" "$RUNS" <<'PY'
import json, sys
out, image_id, cpu, versions, runs = sys.argv[1:6]
info = json.load(open(f"{out}/docker_info.json"))
info.update({"image_id": image_id, "cpu_model": cpu.strip(), "versions": json.loads(versions),
             "warm_up": "1 call per process, numba from the build-time cache",
             "runs_per_pair": int(runs)})
json.dump(info, open(f"{out}/env.json", "w"), indent=2)
PY
rm "$OUT/docker_info.json"
"$PY" "$(dirname "$0")/summarize.py" "$OUT"
