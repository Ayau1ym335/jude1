"""XC-EXP-02 summary: series.jsonl -> agreement.csv, timing.csv, incremental.csv, summary.json.

    python summarize.py <out_dir>

Agreement: our count against CGAL's for every case the oracle can hold. Timing: time vs m for
both detectors, with the scaling exponent alpha of time ∝ m^alpha (least squares on
log(median) against log(faces)). Incremental: full vs incremental re-check after a local edit.
"""

import csv
import json
import math
from pathlib import Path
import sys
from typing import Any


def fit_alpha(points: list[tuple[int, float]]) -> float | None:
    pts = [(math.log(m), math.log(t)) for m, t in points if m > 0 and t > 0]
    if len(pts) < 2:
        return None
    mx = sum(x for x, _ in pts) / len(pts)
    my = sum(y for _, y in pts) / len(pts)
    sxx = sum((x - mx) ** 2 for x, _ in pts)
    return sum((x - mx) * (y - my) for x, y in pts) / sxx if sxx else None


def summarize(out: Path) -> dict[str, Any]:
    rows = [json.loads(line) for line in (out / "series.jsonl").read_text().splitlines() if line]
    errors = [r for r in rows if "error" in r]
    agree = [r for r in rows if r.get("kind") == "agree" and "error" not in r]
    timing = [r for r in rows if r.get("kind") == "time" and "error" not in r]
    inc = [r for r in rows if r.get("kind") == "incremental" and "error" not in r]
    with (out / "agreement.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["case", "faces", "ours", "cgal", "oracle_holds", "agree", "candidate_pairs",
                    "degenerate_faces", "input_sha256"])  # fmt: skip
        for r in agree:
            w.writerow([r["case"], r["faces"], r["ours"], r.get("cgal", ""), r["oracle_holds"],
                        r.get("agree", ""), r["candidate_pairs"], r["degenerate_faces"],
                        r["input_sha256"]])  # fmt: skip
    with (out / "timing.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["case", "faces", "count", "cgal_count", "candidate_pairs", "ours_median_s",
                    "ours_p95_s", "cgal_median_s", "cgal_p95_s", "cgal_build_s"])  # fmt: skip
        for r in timing:
            w.writerow([r["case"], r["faces"], r["count"], r["cgal_count"], r["candidate_pairs"],
                        f"{r['ours_median_s']:.6f}", f"{r['ours_p95_s']:.6f}",
                        f"{r['cgal_median_s']:.6f}", f"{r['cgal_p95_s']:.6f}",
                        f"{r['cgal_build_s']:.6f}"])  # fmt: skip
    with (out / "incremental.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["case", "faces", "edited_faces", "edit", "full_count", "incremental_count",
                    "equal_on_edited_faces", "full_median_s", "incremental_median_s",
                    "incremental_p95_s", "speedup"])  # fmt: skip
        for r in inc:
            for edit in ("bump", "fold"):
                e = r[edit]
                w.writerow([r["case"], r["faces"], r["edited_faces"], edit, e["full_count"],
                            e["incremental_count"], e["equal_on_edited_faces"],
                            f"{e['full_median_s']:.6f}", f"{e['incremental_median_s']:.6f}",
                            f"{e['incremental_p95_s']:.6f}",
                            f"{e['full_median_s'] / e['incremental_median_s']:.1f}"])  # fmt: skip
    compared = [r for r in agree if r["oracle_holds"]]
    single = [r for r in timing if r["case"].startswith("sphere:")]
    ghost = [r for r in timing if r["case"].startswith("ghost_gap:")]
    return {
        "rows": len(rows),
        "errors": errors,
        "agreement": {"cases": len(agree), "compared": len(compared),
                      "agree": sum(1 for r in compared if r["agree"]),
                      "disagree": [r["case"] for r in compared if not r["agree"]],
                      "oracle_cannot_hold": [r["case"] for r in agree if not r["oracle_holds"]]},
        "alpha": {
            "ours_single_shell": fit_alpha([(r["faces"], r["ours_median_s"]) for r in single]),
            "cgal_single_shell": fit_alpha([(r["faces"], r["cgal_median_s"]) for r in single]),
            "ours_ghost_pair": fit_alpha([(r["faces"], r["ours_median_s"]) for r in ghost]),
            "cgal_ghost_pair": fit_alpha([(r["faces"], r["cgal_median_s"]) for r in ghost]),
        },
        "incremental_all_equal": all(r[e]["equal_on_edited_faces"] for r in inc
                                     for e in ("bump", "fold")),
    }  # fmt: skip


if __name__ == "__main__":
    out = Path(sys.argv[1])
    s = summarize(out)
    (out / "summary.json").write_text(json.dumps(s, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: s[k] for k in ("rows", "agreement", "alpha", "incremental_all_equal")}))
    if s["errors"]:
        print(f"{len(s['errors'])} error rows", file=sys.stderr)
