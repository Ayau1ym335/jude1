"""IT-FN-ANA-05: propagate supersession on Postgres (TSK-ANA-05-J; SAF-08, FR-046; TC-FR-046,
TC-SAF-08).

Completion criterion: move a landmark -> the dependent design is not approvable
(DEPENDENCY_SUPERSEDED). The landmark-change and approval endpoints arrive with their own tasks
(FN-ANA-02, FN-REV-04); here the landmark change calls ``propagate`` in its transaction, as it
will, and approval's gate ``ensure_version_current`` answers.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
from typing import Any
import uuid

import psycopg
from psycopg.types.json import Jsonb
import pytest

from jude_api.domain.ana.supersession import (
    ensure_landmark_set_active,
    ensure_version_current,
    propagate,
)
from jude_api.domain.rev.versions import draft_for_edit
from jude_api.platform.errors import ApiError
from jude_api.platform.iam import Requester

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000e1")
CASE = "J-00000068"
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
WHO = Requester(user_id=TECH, role="technician", session_id="0" * 64, ui_session_id=None)
IDENTITY = [1.0 if i % 5 == 0 else 0.0 for i in range(16)]


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


@contextmanager
def app_conn(url: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute("SET ROLE app_rw")
        c.commit()
        yield c


@dataclass
class Graph:
    scan: uuid.UUID
    landmarks: uuid.UUID
    frame: uuid.UUID
    measurements: uuid.UUID
    saved: uuid.UUID
    approved: uuid.UUID
    approval: uuid.UUID


def one(c: psycopg.Connection[Any], sql: str, params: tuple[Any, ...]) -> uuid.UUID:
    row = c.execute(sql, params).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def build(url: str, tag: str) -> Graph:
    """scan -> landmark set -> frame -> measurement set + design (a saved and an approved
    version, the approved one with its approval record)."""
    with psycopg.connect(url) as c:
        scan = one(c, """INSERT INTO geometry.scan (case_id, status, original_sha, file_name,
                             size_bytes, uploaded_by) VALUES (%s, 'uploaded', %s, 'x.stl', 84, %s)
                         RETURNING id""", (CASE, sha(tag), TECH))  # fmt: skip
        ls = one(c, """INSERT INTO geometry.landmark_set (scan_id, version, reference_topology_sha,
                           frame_definition_id, frame_definition_version, created_by)
                       VALUES (%s, 1, %s, 'FD-1', 1, %s) RETURNING id""",
                 (scan, sha(tag + "topo"), TECH))  # fmt: skip
        frame = one(c, """INSERT INTO geometry.frame (scan_id, landmark_set_id, from_frame,
                              to_frame, matrix, det, provenance, created_by)
                          VALUES (%s, %s, 'F_scan', 'F_anat', %s, 1.0, '{}', %s) RETURNING id""",
                    (scan, ls, IDENTITY, TECH))  # fmt: skip
        ms = one(c, """INSERT INTO geometry.measurement_set (frame_id, config_version,
                           landmark_set_sha, source_mesh_sha, software_version, created_by)
                       VALUES (%s, 1, %s, %s, '0.0.0', %s) RETURNING id""",
                 (frame, sha(tag + "ls"), sha(tag + "mesh"), TECH))  # fmt: skip
        design = one(c, """INSERT INTO geometry.design (case_id, scan_id, frame_id, created_by)
                           VALUES (%s, %s, %s, %s) RETURNING id""",
                     (CASE, scan, frame, TECH))  # fmt: skip
        versions = []
        for n, path in ((1, ("saved",)), (2, ("saved", "reviewed_pass", "approved"))):
            v = one(c, """INSERT INTO geometry.design_version (design_id, number, status, scan_sha,
                              frame_id, config_version, params_sha, geometry_sha, created_by)
                          VALUES (%s, %s, 'draft', %s, %s, 1, %s, %s, %s) RETURNING id""",
                    (design, n, sha(tag), frame, sha(f"{tag}p{n}"), sha(f"{tag}g{n}"),
                     TECH))  # fmt: skip
            for status in path:
                c.execute("UPDATE geometry.design_version SET status = %s WHERE id = %s",
                          (status, v))  # fmt: skip
            versions.append(v)
        approval = one(c, """INSERT INTO governance.approval (design_version_id, geometry_sha,
                                 params_sha, scan_sha, measurement_set_id, prescription_sha,
                                 checklist_version, checklist_answers, config_version,
                                 self_approval, statement_text, approver_id, approver_role)
                             VALUES (%s, %s, %s, %s, %s, %s, 1, '{}', 1, false, 'statement', %s,
                                     'technician') RETURNING id""",
                       (versions[1], sha(f"{tag}g2"), sha(f"{tag}p2"), sha(tag), ms,
                        sha("rx"), TECH))  # fmt: skip
    return Graph(scan, ls, frame, ms, versions[0], versions[1], approval)


@pytest.fixture
def url(empty_db_url: str, seed_user: Callable[..., None]) -> str:
    from jude_api.db.migrate import upgrade

    upgrade(empty_db_url)
    seed_user(empty_db_url, TECH)
    with psycopg.connect(empty_db_url) as c:
        c.execute("""INSERT INTO clinical."case" (case_id, status, created_by)
                     VALUES (%s, 'active', %s)""", (CASE, TECH))  # fmt: skip
        c.execute("""INSERT INTO governance.config_version (version, document, test_only, state,
                         controlled, published_by) VALUES (1, %s, true, 'active', false, %s)""",
                  (Jsonb({"schema": "config/1", "sections": {}}), TECH))  # fmt: skip
    return empty_db_url


def change(url: str, upstream: Any, upstream_id: uuid.UUID) -> Any:
    with app_conn(url) as c, c.transaction():
        return propagate(c, WHO, upstream, upstream_id, case_id=CASE, now=NOW)


def gate(url: str, check: Callable[..., None], object_id: uuid.UUID) -> str | None:
    with app_conn(url) as c:
        try:
            check(c, object_id)
        except ApiError as e:
            return e.code
    return None


def events(url: str) -> list[tuple[str, str, dict[str, Any]]]:
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT e.type, e.object_id, s.summary_after FROM audit.audit_event e"
            " JOIN audit.audit_summary s ON s.seq = e.seq WHERE e.type LIKE '%%.superseded'"
            " ORDER BY e.seq"
        ).fetchall()
    return [(r[0], r[1], dict(r[2])) for r in rows]


def status(url: str, version: uuid.UUID) -> str:
    with psycopg.connect(url) as c:
        row = c.execute("SELECT status FROM geometry.design_version WHERE id = %s",
                        (version,)).fetchone()  # fmt: skip
    assert row is not None
    return str(row[0])


def superseded(url: str, table: str, object_id: uuid.UUID) -> tuple[Any, ...]:
    with psycopg.connect(url) as c:
        row = c.execute(f"SELECT superseded_at, superseded_by, superseded_reason FROM {table}"  # noqa: S608 - test constant
                        " WHERE id = %s", (object_id,)).fetchone()  # fmt: skip
    assert row is not None
    return tuple(row)


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_a_moved_landmark_makes_the_design_not_approvable(url: str) -> None:
    g = build(url, "a")
    assert gate(url, ensure_version_current, g.approved) is None
    done = change(url, "landmark_set", g.landmarks)  # a landmark of the set was moved
    assert done.counts() == {"landmark_sets": 0, "frames": 1, "measurement_sets": 1,
                             "design_versions": 2}  # fmt: skip
    assert gate(url, ensure_version_current, g.saved) == "DEPENDENCY_SUPERSEDED"
    assert gate(url, ensure_version_current, g.approved) == "DEPENDENCY_SUPERSEDED"
    assert (status(url, g.saved), status(url, g.approved)) == ("superseded", "superseded")
    source = {"type": "landmark_set", "id": str(g.landmarks)}
    assert superseded(url, "geometry.frame", g.frame) == (NOW, source, "landmark_changed")
    assert superseded(url, "geometry.measurement_set", g.measurements)[1:] == (
        source, "landmark_changed")  # fmt: skip
    assert superseded(url, "geometry.landmark_set", g.landmarks) == (None, None, None)
    assert [(t, o) for t, o, _ in events(url)] == [
        ("frame.superseded", str(g.frame)),
        ("measurement.superseded", str(g.measurements)),
        *sorted([("design.superseded", str(g.saved)), ("design.superseded", str(g.approved))],
                key=lambda e: e[1]),
    ]  # fmt: skip
    assert all(
        s == {"superseded_by": source, "reason": "landmark_changed"} for *_, s in events(url)
    )


def test_approvals_keep_their_record(url: str) -> None:
    g = build(url, "b")
    change(url, "landmark_set", g.landmarks)
    with psycopg.connect(url) as c:
        row = c.execute("SELECT design_version_id, reapproval_required FROM governance.approval"
                        " WHERE id = %s", (g.approval,)).fetchone()  # fmt: skip
    assert row == (g.approved, False)  # kept; its version is no longer exportable (superseded)


# --- the other upstream changes ------------------------------------------------------------------


def test_a_cleanup_change_supersedes_the_landmark_sets_too(url: str) -> None:
    g = build(url, "c")
    done = change(url, "scan", g.scan)
    assert done.counts() == {"landmark_sets": 1, "frames": 1, "measurement_sets": 1,
                             "design_versions": 2}  # fmt: skip
    assert superseded(url, "geometry.landmark_set", g.landmarks)[2] == "cleanup_changed"
    assert gate(url, ensure_landmark_set_active, g.landmarks) == "DEPENDENCY_SUPERSEDED"
    assert events(url)[0][0] == "landmark.superseded"


def test_a_frame_recomputation_supersedes_from_the_frame_down(url: str) -> None:
    g = build(url, "d")
    done = change(url, "frame", g.frame)
    assert done.counts() == {"landmark_sets": 0, "frames": 1, "measurement_sets": 1,
                             "design_versions": 2}  # fmt: skip
    assert superseded(url, "geometry.frame", g.frame)[2] == "frame_recomputed"
    assert gate(url, ensure_landmark_set_active, g.landmarks) is None


def test_unrelated_anatomy_is_untouched(url: str) -> None:
    g, other = build(url, "e"), build(url, "f")
    change(url, "landmark_set", g.landmarks)
    assert gate(url, ensure_version_current, other.approved) is None
    assert superseded(url, "geometry.frame", other.frame) == (None, None, None)
    assert status(url, other.saved) == "saved"


def test_propagating_again_changes_nothing(url: str) -> None:
    g = build(url, "g")
    change(url, "landmark_set", g.landmarks)
    first = events(url)
    again = change(url, "landmark_set", g.landmarks)
    later = change(url, "scan", g.scan)  # only the landmark set is still live
    assert again.counts() == {"landmark_sets": 0, "frames": 0, "measurement_sets": 0,
                              "design_versions": 0}  # fmt: skip
    assert later.counts()["landmark_sets"] == 1 and later.counts()["frames"] == 0
    assert events(url)[: len(first)] == first and len(events(url)) == len(first) + 1
    assert superseded(url, "geometry.frame", g.frame)[2] == "landmark_changed"  # unchanged


def test_a_supersession_is_final(url: str) -> None:
    g = build(url, "h")
    change(url, "frame", g.frame)
    with app_conn(url) as c, pytest.raises(psycopg.errors.RaiseException, match="ILLEGAL_STATE"):
        c.execute("UPDATE geometry.frame SET superseded_at = NULL, superseded_by = NULL,"
                  " superseded_reason = NULL WHERE id = %s", (g.frame,))  # fmt: skip
    with psycopg.connect(url) as c, pytest.raises(psycopg.errors.CheckViolation):
        c.execute("UPDATE geometry.measurement_set SET superseded_at = now() WHERE id = %s",
                  (build(url, "i").measurements,))  # fmt: skip


def test_superseded_anatomy_never_comes_back_as_fresh_work(url: str) -> None:
    g = build(url, "j")
    change(url, "landmark_set", g.landmarks)
    with app_conn(url) as c, pytest.raises(ApiError) as e:
        draft_for_edit(c, g.approved, TECH)
    assert e.value.code == "DEPENDENCY_SUPERSEDED"
    assert gate(url, ensure_version_current, uuid.uuid4()) == "NOT_FOUND"
    assert gate(url, ensure_landmark_set_active, uuid.uuid4()) == "NOT_FOUND"
    with pytest.raises(ValueError, match="upstream"):
        change(url, "design", g.saved)


def test_the_gate_checks_the_version_and_its_frame_each(url: str) -> None:
    g = build(url, "k")
    with psycopg.connect(url) as c:  # the version alone superseded (its frame still current)
        c.execute("UPDATE geometry.design_version SET status = 'superseded' WHERE id = %s",
                  (g.saved,))  # fmt: skip
        # the frame alone superseded, its version not (as before a propagation reached it)
        c.execute("""UPDATE geometry.frame SET superseded_at = now(),
                         superseded_by = '{"type": "frame", "id": "x"}',
                         superseded_reason = 'frame_recomputed'
                      WHERE id = %s""", (build(url, "l").frame,))  # fmt: skip
        row = c.execute("SELECT v.id FROM geometry.design_version v JOIN geometry.frame f"
                        " ON f.id = v.frame_id WHERE f.superseded_at IS NOT NULL"
                        " AND v.status = 'approved'").fetchone()  # fmt: skip
    assert row is not None
    assert gate(url, ensure_version_current, g.saved) == "DEPENDENCY_SUPERSEDED"
    assert gate(url, ensure_version_current, g.approved) is None
    assert gate(url, ensure_version_current, uuid.UUID(str(row[0]))) == "DEPENDENCY_SUPERSEDED"
