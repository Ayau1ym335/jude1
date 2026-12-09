"""UT-FN-SCN-04: the unit candidates and the factors (TSK-SCN-04-B; FR-012, SAF-04; ALG-30).

The confirmation, the job and the gates run on Postgres: tests/integration/test_scn_units_db.py;
the scaling itself: services/worker/tests/test_scn_to_mm.py.
"""

from jude_api.domain.scn.units import UNIT_FACTORS, candidates
from jude_api.platform.authz import matrix
from jude_kernel.k03_frames.units import UNIT_FACTORS as KERNEL_FACTORS


def test_the_factors_are_the_kernels() -> None:
    assert dict(UNIT_FACTORS) == dict(KERNEL_FACTORS)
    assert list(UNIT_FACTORS) == ["mm", "cm", "m", "inch"]


def test_all_four_candidates_side_by_side_largest_extent_first() -> None:
    report = {"bbox_min": [-1.0, 0.0, 2.0], "bbox_max": [3.0, 12.0, 4.5]}  # extents 4, 12, 2.5
    shown = candidates(report)
    assert [c["unit"] for c in shown] == ["mm", "cm", "m", "inch"]  # fixed order, no proposal
    assert shown[0] == {"unit": "mm", "factor": 1.0, "extents_mm": [12.0, 4.0, 2.5]}
    assert shown[1]["extents_mm"] == [120.0, 40.0, 25.0]
    assert shown[2]["extents_mm"] == [12000.0, 4000.0, 2500.0]
    assert shown[3]["extents_mm"] == [12.0 * 25.4, 4.0 * 25.4, 2.5 * 25.4]


def test_no_bounding_box_no_candidates() -> None:
    assert candidates(None) == [] == candidates({}) == candidates({"bbox_min": [0, 0, 0]})


def test_only_technicians_confirm_the_unit() -> None:
    assert matrix().allowed("technician", "FN-SCN-04")
    assert not matrix().allowed("clinic_admin", "FN-SCN-04")
