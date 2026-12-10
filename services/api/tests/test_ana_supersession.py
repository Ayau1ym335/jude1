"""UT-FN-ANA-05: the supersession map (TSK-ANA-05-J; SAF-08, FR-046).

The propagation runs on Postgres: tests/integration/test_ana_supersession_db.py.
"""

from jude_api.domain.ana.supersession import REASON_OF, Superseded
from jude_api.domain.rev.states import Event, Status, next_status


def test_each_upstream_change_has_its_reason() -> None:
    assert REASON_OF == {"scan": "cleanup_changed", "landmark_set": "landmark_changed",
                         "frame": "frame_recomputed"}  # fmt: skip


def test_every_version_status_can_be_superseded_and_it_is_final() -> None:
    for status in Status:
        assert next_status(status, Event.SUPERSEDE) is Status.SUPERSEDED


def test_counts() -> None:
    s = Superseded(frames=["f"], design_versions=["a", "b"])
    assert s.counts() == {"landmark_sets": 0, "frames": 1, "measurement_sets": 0,
                          "design_versions": 2}  # fmt: skip
