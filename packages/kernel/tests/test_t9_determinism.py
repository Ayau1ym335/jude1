"""CI-FN-OPS-04: determinism regression of the T9 reference designs (VER-07, R-29; TSK-OPS-04-C).

Completion criterion: one distinct hash per design, equal to the stored golden.

- **Every PR** (CI ``determinism`` stage): each design is regenerated once and must give its
  golden hashes.
- **Nightly:** with ``JUDE_DETERMINISM_RUNS=100``, each design is regenerated 100 times,
  alternating a cold and a warm per-op cache. The set of hashes must be exactly
  {golden}.

A difference fails the build. A second-host difference goes to the ADR-010 fallback decision
(IDR-19).
"""

import importlib.util
import json
import os
from pathlib import Path
from typing import Any

import pytest

from jude_kernel.core import MeshArrays
from jude_kernel.k08_replay import mesh_geometry_sha256

ROOT = Path(__file__).resolve().parents[3]
T9 = json.loads((ROOT / "tests" / "fixtures" / "T9" / "reference_designs.json").read_text())
RUNS = int(os.environ.get("JUDE_DETERMINISM_RUNS", "1"))

_spec = importlib.util.spec_from_file_location("t9", ROOT / "tools" / "determinism" / "t9.py")
assert _spec is not None and _spec.loader is not None
t9: Any = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(t9)


def test_t9_has_ten_distinct_reference_designs() -> None:
    designs = T9["designs"]
    assert len(designs) == 10 and len({d["id"] for d in designs}) == 10
    assert len({d["expected"]["geometry_sha"] for d in designs}) == 10


@pytest.mark.determinism
@pytest.mark.parametrize("spec", T9["designs"], ids=[d["id"] for d in T9["designs"]])
def test_completion_criterion_one_hash_per_design_equal_to_the_golden(spec: dict[str, Any]) -> None:
    mesh, file_sha = t9.original(spec["source_phantom"])
    assert file_sha == spec["source_file_sha256"]  # the phantom file itself is unchanged
    assert mesh_geometry_sha256(mesh) == spec["expected"]["original_sha"]
    hashes, prepared = set(), set()
    cache: dict[str, MeshArrays] = {}
    for i in range(RUNS):
        r = t9.regenerate(spec, cache if i % 2 else None)
        assert r.reason_code is None, r.reason_code
        cache.update(r.new_cache)
        hashes.add(r.geometry_sha)
        prepared.add(r.scan_prepared_sha)
    assert hashes == {spec["expected"]["geometry_sha"]}
    assert prepared == {spec["expected"]["scan_prepared_sha"]}
