"""UT-FN-OPS-10 / IT-FN-OPS-10: the VER-22 evidence pack (TSK-OPS-10-O; VER-22, STK-06).

Completion criterion: the signed record lists each control with evidence. The pack lists every
control with its SRS pass criterion and every evidence item, marks missing evidence, and cannot
look complete when something is missing. Synthetic repositories only; the last test scans this
repository.
"""

from datetime import UTC, datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _load() -> ModuleType:
    path = ROOT / "scripts/ops/privacy_inspection.py"
    spec = importlib.util.spec_from_file_location("privacy_inspection", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["privacy_inspection"] = mod
    spec.loader.exec_module(mod)
    return mod


P = _load()
COMMIT = "0123456789abcdef0123456789abcdef01234567"
AT = datetime(2026, 12, 18, 10, 30, tzinfo=UTC)
ALL_DOCS = {k: f"REF-{i}" for i, k in enumerate(P.DOCUMENTS)}
ALL_TCS = sorted({tc for c in P.CONTROLS for tc in c.test_cases})


def manifest(**over: Any) -> dict[str, Any]:
    return {"deployment": "staging", "commit": COMMIT, "ci_run": "CI-RUN-1",
            "evidence": dict(ALL_DOCS)} | over  # fmt: skip


def pack(data: dict[str, Any], tagged: dict[str, list[str]] | None = None,
         scanned: str | None = COMMIT) -> Any:  # fmt: skip
    tagged = {tc: [f"tests/test_{tc}.py"] for tc in ALL_TCS} if tagged is None else tagged
    return P.build_pack(P.parse_manifest(data), tagged, scanned_commit=scanned, generated_at=AT)


def _srs_criteria() -> dict[str, str]:
    rows = (ROOT / "docs/design/06_SRS_v0.3_section5.md").read_text(encoding="utf-8").splitlines()
    out = {}
    for row in rows:
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        if len(cells) >= 6 and re.fullmatch(r"SEC-\d\d", cells[0]):
            out[cells[0]] = cells[5]
    return out


def test_controls_are_the_ver22_set_with_their_srs_criteria_verbatim() -> None:
    srs = _srs_criteria()
    assert [c.requirement for c in P.CONTROLS] == [
        "SEC-04", "SEC-10", "SEC-11", "SEC-12", "SEC-13", "SEC-14", "SEC-17", "SEC-18"]  # fmt: skip
    for c in P.CONTROLS:
        assert c.criterion == srs[c.requirement], c.requirement
        assert c.documents or c.test_cases  # every control has evidence to inspect


def test_completion_criterion_each_control_with_its_evidence() -> None:
    result = pack(manifest())
    assert result.missing == 0
    text = result.text
    assert "| Evidence complete | yes |" in text
    for c in P.CONTROLS:
        section = text.split(f"### {c.requirement}: {c.title}\n")[1].split("### ")[0]
        assert f"Pass criterion (SRS): {c.criterion}" in section
        assert "Inspector: [ ] pass  [ ] fail" in section
        for key in c.documents:
            assert f"| {P.DOCUMENTS[key]} | {ALL_DOCS[key]} | present |" in section
        for tc in c.test_cases:
            assert f"| Tests carrying {tc} | tests/test_{tc}.py | present |" in section
        assert ("| CI run on the deployed commit | CI-RUN-1 | present |" in section) == bool(
            c.test_cases
        )
    assert f"| {P.MISSING} |" not in text and f"({P.MISSING}" not in text


@pytest.mark.parametrize(
    ("data", "tagged", "scanned", "missing", "expect"),
    [
        (manifest(evidence={k: v for k, v in ALL_DOCS.items() if k != "tls_scan"}), None, COMMIT,
         1, f"| TLS scan of the deployment |  | {P.MISSING} |"),
        # decision_record serves SEC-10 and SEC-18: missing in both
        (manifest(evidence={k: v for k, v in ALL_DOCS.items() if k != "decision_record"}), None,
         COMMIT, 2, f"| Privacy decision record DR-2026-11-12 |  | {P.MISSING} |"),
        (manifest(ci_run=None), None, COMMIT, 5,
         f"| CI run on the deployed commit |  | {P.MISSING} |"),
        (manifest(), {tc: ["t.py"] for tc in ALL_TCS if tc != "TC-SEC-17"}, COMMIT, 1,
         f"| Tests carrying TC-SEC-17 |  | {P.MISSING} |"),
        (manifest(), None, "f" * 40, 1, f"{'f' * 40} ({P.MISSING}: not the deployed commit)"),
        (manifest(), None, None, 1, f"| Scanned commit | unknown ({P.MISSING}"),
    ],
)  # fmt: skip
def test_missing_evidence_is_marked_and_counted(data: dict[str, Any],
                                                tagged: dict[str, list[str]] | None,
                                                scanned: str | None, missing: int,
                                                expect: str) -> None:  # fmt: skip
    result = pack(data, tagged, scanned)
    assert result.missing == missing
    assert expect in result.text
    assert f"| Evidence complete | no: {missing} item(s) {P.MISSING} |" in result.text


def test_the_last_line_is_the_digest_of_the_lines_above() -> None:
    text = pack(manifest()).text
    body, last = text[: text.rindex("Pack SHA-256")], text.splitlines()[-1]
    assert last == f"Pack SHA-256 (all lines above): {hashlib.sha256(body.encode()).hexdigest()}"
    assert pack(manifest()).text == text  # same input, same pack


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([], "JSON object"),
        (manifest(extra=1), "unknown field(s): extra"),
        (manifest(deployment=""), "deployment"),
        (manifest(commit="abc123"), "40-character"),
        (manifest(commit=COMMIT.upper()), "40-character"),
        (manifest(evidence={"tls_scn": "x"}), "unknown document(s): tls_scn"),
        (manifest(evidence={"tls_scan": "a\nb"}), "single-line"),
        (manifest(evidence={"tls_scan": "x" * 301}), "at most 300"),
        (manifest(ci_run=7), "ci_run"),
    ],
)
def test_an_invalid_manifest_is_refused(data: Any, message: str) -> None:
    with pytest.raises(P.ManifestError, match=re.escape(message)):
        P.parse_manifest(data)


def test_tagged_files_are_found_by_whole_id_in_source_files_only(tmp_path: Path) -> None:
    def put(rel: str, text: str) -> None:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")

    put("services/api/tests/test_b.py", "# TC-SEC-17: gate")
    put("services/api/tests/test_a.py", "# TC-SEC-17 and TC-SEC-12")
    put("tools/wording/terms.json", '{"note": "TC-SEC-18"}')
    put("services/api/tests/test_c.py", "# TC-SEC-170 is another id")
    put("packages/contracts/node_modules/x/index.ts", "// TC-SEC-17")
    put("services/api/notes.md", "TC-SEC-17")  # not a source file
    put("docs/x.py", "TC-SEC-17")  # outside the scanned trees
    found = P.find_tagged(tmp_path, {"TC-SEC-17", "TC-SEC-12", "TC-SEC-18", "TC-SEC-11"})
    assert found == {
        "TC-SEC-11": [],
        "TC-SEC-12": ["services/api/tests/test_a.py"],
        "TC-SEC-17": ["services/api/tests/test_a.py", "services/api/tests/test_b.py"],
        "TC-SEC-18": ["tools/wording/terms.json"],
    }


def test_templates_follow_the_pack() -> None:
    evidence = json.loads(
        (ROOT / "docs/runbooks/templates/FN-OPS-10-evidence.json").read_text(encoding="utf-8")
    )
    assert set(evidence) == {"deployment", "commit", "ci_run", "evidence"}
    assert list(evidence["evidence"]) == list(P.DOCUMENTS)
    record = (ROOT / "docs/runbooks/templates/FN-OPS-10-record.md").read_text(encoding="utf-8")

    def headings(text: str) -> list[str]:
        return [line for line in text.splitlines() if line.startswith("#")]

    assert headings(record) == headings(pack(manifest()).text)


def test_cli_scans_this_repository(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(manifest()), encoding="utf-8")
    code = P.main(["--manifest", str(path), "--root", str(ROOT)])
    out, err = capsys.readouterr()
    assert "services/api/tests/integration/test_cfg_privacy_gate_db.py" in out  # TC-SEC-17
    assert "tools/wording/terms.json" in out  # TC-SEC-18
    assert "services/api/tests/integration/test_cas_consent_db.py" in out  # TC-SEC-12
    # the manifest names a commit that is not this checkout, so the pack is never complete here
    assert code == 1 and "evidence incomplete" in err
    assert "not the deployed commit" in out


def test_cli_usage(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert P.main([]) == 2
    assert P.main(["--manifest", str(tmp_path / "absent.json")]) == 2
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(manifest(commit="x")), encoding="utf-8")
    assert P.main(["--manifest", str(bad)]) == 2
    assert "refused: commit" in capsys.readouterr().err
