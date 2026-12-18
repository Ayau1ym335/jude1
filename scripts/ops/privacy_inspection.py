"""FN-OPS-10 Privacy inspection support (TSK-OPS-10-O; VER-22, STK-06).

Generates the evidence pack for the VER-22 privacy inspection that must exist before the first
real scan (SEC-17). The privacy specialist inspects each control, marks it pass or fail, signs,
and gives the record an ID. The clinic admin then enters that ID as
``privacy_records.ver22_record_id`` (FN-CFG-08). Runbook: docs/runbooks/FN-OPS-10.md.

    python scripts/ops/privacy_inspection.py --manifest evidence.json > ver22-pack.md

- **Controls** (``CONTROLS``): the VER-22 controls named in FN-OPS-10 and TSK-OPS-10-O, with
  each pass criterion quoted from the SRS.
- **Automated evidence** is found, not listed by hand: every file in the repository that carries
  a control's test-case ID (e.g. ``TC-SEC-17``), plus the CI run on the deployed commit.
- **Document evidence** (deployment record, decision record, TLS scan, ...) comes from the
  operator's manifest. The manifest holds *references* only: IDs, paths, URLs. It never holds the
  documents or any patient data. Template: docs/runbooks/templates/FN-OPS-10-evidence.json.
- Missing evidence is printed as MISSING. Such a pack cannot be signed as pass, and
  ``real_patient_data_enabled`` stays false.
- The last line is the SHA-256 of the lines above it, so the signed copy can be matched to what
  was generated.

Exit codes: 0 evidence complete; 1 evidence missing (the pack is still printed); 2 usage or
invalid manifest.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Final

ROOT: Final = Path(__file__).resolve().parents[2]
SCAN_DIRS: Final = ("apps/web/src", "packages", "services", "tools")
SCAN_SUFFIXES: Final = frozenset({".py", ".ts", ".tsx", ".json", ".sql", ".sh"})
SKIP_DIRS: Final = frozenset({"node_modules", "__pycache__", ".venv", "dist", ".next"})
REF_MAX: Final = 300
MISSING: Final = "MISSING"

DOCUMENTS: Final[dict[str, str]] = {
    "deployment_record": "Deployment record: Supabase project, region, storage of backups and "
    "logs; Supabase encryption statement for database, storage and backups",
    "decision_record": "Privacy decision record DR-2026-11-12",
    "tls_scan": "TLS scan of the deployment",
    "erasure_test_record": "Erasure run on a test case (FN-CAS-08)",
    "backup_purge_record": "Backup purge record for the erased test case",
    "backup_encryption": "Encryption of any self-managed backup target (or: none is used)",
    "incident_procedure": "Incident procedure approved by the product owner",
    "tabletop_record": "Tabletop exercise record",
}


@dataclass(frozen=True)
class Control:
    requirement: str
    title: str
    criterion: str  # the SRS acceptance criterion, verbatim
    documents: tuple[str, ...] = ()
    test_cases: tuple[str, ...] = ()


CONTROLS: Final = (
    Control("SEC-04", "Encrypted transport",
            "TLS scan shows no protocol below 1.2 and no plaintext endpoint",
            documents=("tls_scan",)),
    Control("SEC-10", "Data location (residency)",
            "Deployment record names the Supabase project, region and the storage of backups and "
            "logs, and cites DR-2026-11-12",
            documents=("deployment_record", "decision_record")),
    Control("SEC-11", "Retention and erasure procedure",
            "On a test case: after erasure no file or row for the case is retrievable via API or "
            "DB; tombstone event present; backup purge record exists",
            documents=("erasure_test_record", "backup_purge_record"),
            test_cases=("TC-SEC-11",)),
    Control("SEC-12", "Consent reference before upload",
            "Upload to a case without consent reference returns CONSENT_REF_MISSING; consent "
            "reference change logged; scope values enumerated exactly as stated",
            test_cases=("TC-SEC-12",)),
    Control("SEC-13", "Encryption at rest",
            "Deployment record cites the Supabase encryption statement for database, storage and "
            "backups; any self-managed backup target is encrypted",
            documents=("deployment_record", "backup_encryption"),
            test_cases=("TC-SEC-13",)),
    Control("SEC-14", "Incident and breach handling",
            "Incident procedure approved by product owner, consistent with the clinic contract; "
            "tabletop exercise record exists before pilot",
            documents=("incident_procedure", "tabletop_record")),
    Control("SEC-17", "Real-patient-data gate",
            "With flag false, upload returns REAL_DATA_DISABLED; enabling without decision record "
            "ID and VER-22 record ID is refused; enabling is logged",
            test_cases=("TC-SEC-17",)),
    Control("SEC-18", "Scans treated as pseudonymised personal data",
            'Classification recorded in DR-2026-11-12; UI, docs and DATA-10 wording use "no '
            'direct identifiers", not "anonymised"; prescription files covered by SEC-13, SEC-15, '
            'SEC-16; VER-09 lint flag list includes "анонимизирован"',
            documents=("decision_record",),
            test_cases=("TC-SEC-18", "TC-SEC-15", "TC-SEC-16")),
)  # fmt: skip


class ManifestError(ValueError):
    pass


@dataclass(frozen=True)
class Manifest:
    deployment: str
    commit: str
    ci_run: str | None
    evidence: dict[str, str]


def _ref(value: Any, what: str) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > REF_MAX or not value.isprintable():
        raise ManifestError(f"{what}: a single-line reference of at most {REF_MAX} characters")
    return value.strip() or None


def parse_manifest(data: Any) -> Manifest:
    if not isinstance(data, dict):
        raise ManifestError("the manifest is a JSON object")
    unknown = sorted(set(data) - {"deployment", "commit", "ci_run", "evidence"})
    if unknown:
        raise ManifestError(f"unknown field(s): {', '.join(unknown)}")
    deployment = _ref(data.get("deployment"), "deployment")
    if deployment is None:
        raise ManifestError("deployment: name the inspected deployment (e.g. staging)")
    commit = data.get("commit")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ManifestError("commit: the full 40-character git commit of the deployment")
    evidence = data.get("evidence", {})
    if not isinstance(evidence, dict):
        raise ManifestError("evidence: an object of document references")
    unknown = sorted(set(evidence) - set(DOCUMENTS))
    if unknown:
        raise ManifestError(f"evidence: unknown document(s): {', '.join(unknown)}")
    refs = {k: r for k in sorted(evidence) if (r := _ref(evidence[k], f"evidence.{k}"))}
    return Manifest(deployment, commit, _ref(data.get("ci_run"), "ci_run"), refs)


def find_tagged(root: Path, test_cases: set[str]) -> dict[str, list[str]]:
    """Repository files (posix paths, sorted) that carry each test-case ID."""
    patterns = {tc: re.compile(rf"\b{re.escape(tc)}\b") for tc in test_cases}
    found: dict[str, list[str]] = {tc: [] for tc in sorted(test_cases)}
    for top in SCAN_DIRS:
        for dirpath, dirnames, filenames in os.walk(root / top):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for name in sorted(filenames):
                path = Path(dirpath) / name
                if path.suffix not in SCAN_SUFFIXES:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                for tc, pattern in patterns.items():
                    if pattern.search(text):
                        found[tc].append(path.relative_to(root).as_posix())
    return {tc: sorted(paths) for tc, paths in found.items()}


def _cell(value: str) -> str:
    return value.replace("|", "\\|")


@dataclass(frozen=True)
class Pack:
    text: str
    missing: int


def build_pack(manifest: Manifest, tagged: dict[str, list[str]], *, scanned_commit: str | None,
               generated_at: datetime) -> Pack:  # fmt: skip
    missing = 0
    body: list[str] = []
    for c in CONTROLS:
        body += [f"### {c.requirement}: {c.title}", "", f"Pass criterion (SRS): {c.criterion}", "",
                 "| Evidence | Reference | Status |", "|---|---|---|"]  # fmt: skip
        for key in c.documents:
            ref = manifest.evidence.get(key)
            missing += ref is None
            body.append(
                f"| {DOCUMENTS[key]} | {_cell(ref or '')} | {'present' if ref else MISSING} |"
            )
        for tc in c.test_cases:
            paths = tagged.get(tc, [])
            missing += not paths
            refs = "<br>".join(_cell(p) for p in paths)
            body.append(f"| Tests carrying {tc} | {refs} | {'present' if paths else MISSING} |")
        if c.test_cases:
            ci = manifest.ci_run
            missing += ci is None
            body.append(f"| CI run on the deployed commit | {_cell(ci or '')} | "
                        f"{'present' if ci else MISSING} |")  # fmt: skip
        body += ["", "Inspector: [ ] pass  [ ] fail   Notes:", ""]
    same_tree = scanned_commit == manifest.commit
    missing += not same_tree
    complete = "yes" if missing == 0 else f"no: {missing} item(s) {MISSING}"
    head = [
        "# VER-22 privacy inspection record (FN-OPS-10)",
        "",
        "| Field | Value |",
        "|---|---|",
        "| Record ID | (assigned by the privacy specialist at sign-off) |",
        f"| Deployment | {_cell(manifest.deployment)} |",
        f"| Deployed commit | {manifest.commit} |",
        f"| Scanned commit | {scanned_commit or 'unknown'}"
        f"{'' if same_tree else f' ({MISSING}: not the deployed commit)'} |",
        f"| Generated (UTC) | {generated_at.astimezone(UTC).strftime('%Y-%m-%d %H:%M')} |",
        f"| Evidence complete | {complete} |",
        "",
        "Each control is inspected on the deployment named above. A control passes only when its "
        "pass criterion is met and every evidence item is present.",
        "",
        "## Controls",
        "",
    ]
    tail = [
        "## Result and sign-off",
        "",
        "- Any control marked fail, unmarked, or with MISSING evidence: the inspection fails and "
        "real_patient_data_enabled stays false (SEC-17).",
        "- Every control marked pass: the privacy specialist signs and assigns the record ID. The "
        "clinic admin enters it as privacy_records.ver22_record_id together with "
        "decision_record_id (FN-CFG-08). The change is audited (STK-06).",
        "",
        "Record ID:",
        "",
        "Privacy specialist (name, signature, date):",
        "",
    ]
    text = "\n".join(head + body + tail) + "\n"
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return Pack(text + f"Pack SHA-256 (all lines above): {digest}\n", missing)


def _git_head(root: Path) -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True,  # noqa: S607
                             text=True, check=True, timeout=30)  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="privacy_inspection", description=__doc__.split("\n")[0])
    parser.add_argument("--manifest", required=True, type=Path, help="evidence references (JSON)")
    parser.add_argument("--root", type=Path, default=ROOT, help="repository to scan")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    try:
        manifest = parse_manifest(json.loads(args.manifest.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"refused: {exc}\n")
        return 2
    wanted = {tc for c in CONTROLS for tc in c.test_cases}
    pack = build_pack(manifest, find_tagged(args.root, wanted), scanned_commit=_git_head(args.root),
                      generated_at=datetime.now(UTC))  # fmt: skip
    sys.stdout.write(pack.text)
    if pack.missing:
        sys.stderr.write(f"evidence incomplete: {pack.missing} item(s) {MISSING}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
