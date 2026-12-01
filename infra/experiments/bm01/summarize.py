"""XC-EXP-BM01 summary: series.jsonl -> summary.json and results.csv.

    python summarize.py <out_dir>

For every op it fits time ∝ m^alpha by least squares on log(median) against log(faces) over the
icosphere series s4…s8, and reports the table of median / p95 / peak RSS per input.
"""

import csv
import json
import math
from pathlib import Path
import sys


def fit_alpha(points: list[tuple[int, float]]) -> float | None:
    pts = [(math.log(m), math.log(t)) for m, t in points if m > 0 and t > 0]
    if len(pts) < 2:
        return None
    mx = sum(x for x, _ in pts) / len(pts)
    my = sum(y for _, y in pts) / len(pts)
    sxx = sum((x - mx) ** 2 for x, _ in pts)
    return sum((x - mx) * (y - my) for x, y in pts) / sxx if sxx else None


def summarize(out: Path) -> dict[str, object]:
    rows = [json.loads(line) for line in (out / "series.jsonl").read_text().splitlines() if line]
    good = [r for r in rows if "error" not in r]
    with (out / "results.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["input", "op", "faces", "runs", "median_s", "p95_s", "rss_input_kib",
                    "rss_peak_kib", "output_sha256"])  # fmt: skip
        for r in good:
            w.writerow([r["input"], r["op"], r["faces"], r["runs"], f"{r['median_s']:.6f}",
                        f"{r['p95_s']:.6f}", r["rss_input_kib"], r["rss_peak_kib"],
                        r["output_sha256"]])  # fmt: skip
    alpha = {}
    for op in sorted({r["op"] for r in good}):
        series = sorted((r["faces"], r["median_s"]) for r in good
                        if r["op"] == op and r["input"].startswith("T1/icosphere_"))  # fmt: skip
        alpha[op] = fit_alpha(series)
    return {"runs": len(rows), "errors": [r for r in rows if "error" in r], "alpha": alpha}


if __name__ == "__main__":
    out = Path(sys.argv[1])
    s = summarize(out)
    (out / "summary.json").write_text(json.dumps(s, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"rows": s["runs"], "errors": len(s["errors"]), "alpha": s["alpha"]}))
