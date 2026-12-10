"""FN-ANA-05 Propagate supersession (TSK-ANA-05-J; SAF-08, FR-046).

Prevents approval of results built on outdated anatomy. It runs **in the same transaction as
the upstream change** (FN-ANA-05 as amended 2026-12-10, product-owner sign-off), so there is
never a moment where the upstream change is visible and its dependants are not yet superseded.

**Upstream changes** (``propagate``; called by the function that makes the change):

- ``("scan", id)``, reason ``cleanup_changed``: scan_prepared was regenerated (FN-SCN-11); every
  live landmark set and frame of the scan, and everything below them;
- ``("landmark_set", id)``, reason ``landmark_changed``: a landmark was placed, moved or
  deleted (FN-ANA-02); every live frame built from that set, and everything below;
- ``("frame", id)``, reason ``frame_recomputed`` (FN-ANA-03 / FN-KFR-02): the frame itself, and
  everything below.

**Dependency graph** (step 1): scan_prepared → landmark sets → frames → measurement sets and
designs → design versions → approvals. Each live object found is marked superseded (step 2):
landmark sets, frames and measurement sets record when, the upstream change and the reason;
design versions move to ``superseded`` through the state machine (FN-REV-06). Approvals keep
their record; their versions become non-exportable (the export gate refuses a superseded
version). One event per superseded object (step 3): ``landmark.superseded``, ``frame.superseded``,
``measurement.superseded``, ``design.superseded`` {superseded_by, reason}. An object superseded
before is left as it is, with no second event, so a repeated propagation changes nothing.

**Gates**: ``ensure_version_current`` (approval, FN-REV-04, and every step that would use the
version) and ``ensure_landmark_set_active`` (landmark editing, FN-ANA-02) answer 409
DEPENDENCY_SUPERSEDED for a superseded object or one built on superseded anatomy.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Literal
import uuid

import psycopg
from psycopg.types.json import Jsonb

from jude_api.domain.rev.states import Event, Status
from jude_api.domain.rev.versions import transition
from jude_api.platform import aud
from jude_api.platform.errors import ApiError, Gate
from jude_api.platform.iam import Requester

Upstream = Literal["scan", "landmark_set", "frame"]
Reason = Literal["cleanup_changed", "landmark_changed", "frame_recomputed"]
REASON_OF: Final[dict[str, str]] = {"scan": "cleanup_changed", "landmark_set": "landmark_changed",
                                     "frame": "frame_recomputed"}  # fmt: skip


@dataclass
class Superseded:
    """The objects one propagation superseded (ids, in the order they were marked)."""

    landmark_sets: list[str] = field(default_factory=list)
    frames: list[str] = field(default_factory=list)
    measurement_sets: list[str] = field(default_factory=list)
    design_versions: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {"landmark_sets": len(self.landmark_sets), "frames": len(self.frames),
                "measurement_sets": len(self.measurement_sets),
                "design_versions": len(self.design_versions)}  # fmt: skip


def _ids(conn: psycopg.Connection[Any], sql: str, params: tuple[Any, ...]) -> list[uuid.UUID]:
    return [r[0] for r in conn.execute(sql, params).fetchall()]


def propagate(
    conn: psycopg.Connection[Any], who: Requester, upstream: Upstream, upstream_id: uuid.UUID, *,
    case_id: str, now: datetime,
) -> Superseded:  # fmt: skip
    """Supersede everything built on the changed object, in the caller's transaction."""
    if upstream not in REASON_OF:
        raise ValueError(f"unknown upstream {upstream!r}")
    reason = REASON_OF[upstream]
    source = {"type": upstream, "id": str(upstream_id)}
    done = Superseded()

    def mark(table: str, kind: str, ids: list[uuid.UUID], into: list[str]) -> None:
        for object_id in ids:  # FOR UPDATE: two propagations never both mark (and log) one object
            row = conn.execute(f"SELECT superseded_at FROM {table} WHERE id = %s FOR UPDATE",  # noqa: S608 - fixed table names
                               (object_id,)).fetchone()  # fmt: skip
            if row is None or row[0] is not None:
                continue
            conn.execute(
                f"UPDATE {table} SET superseded_at = %s, superseded_by = %s,"  # noqa: S608 - fixed table names
                " superseded_reason = %s WHERE id = %s",
                (now, Jsonb(source), reason, object_id),
            )
            into.append(str(object_id))
            _event(conn, who, kind, table.split(".")[1], object_id, case_id, source, reason, now)

    # step 1: the dependency graph, top down
    if upstream == "scan":
        sets = _ids(conn, "SELECT id FROM geometry.landmark_set WHERE scan_id = %s ORDER BY id",
                    (upstream_id,))  # fmt: skip
        mark("geometry.landmark_set", "landmark.superseded", sets, done.landmark_sets)
        frames = _ids(conn, "SELECT id FROM geometry.frame WHERE scan_id = %s ORDER BY id",
                      (upstream_id,))  # fmt: skip
    elif upstream == "landmark_set":
        frames = _ids(conn, "SELECT id FROM geometry.frame WHERE landmark_set_id = %s ORDER BY id",
                      (upstream_id,))  # fmt: skip
    else:
        frames = [upstream_id]
    mark("geometry.frame", "frame.superseded", frames, done.frames)
    measurement_sets = _ids(conn, "SELECT id FROM geometry.measurement_set"
                                  " WHERE frame_id = ANY(%s) ORDER BY id", (frames,))  # fmt: skip
    mark("geometry.measurement_set", "measurement.superseded", measurement_sets,
         done.measurement_sets)  # fmt: skip
    versions = _ids(
        conn,
        """SELECT v.id FROM geometry.design_version v JOIN geometry.design d ON d.id = v.design_id
            WHERE (d.frame_id = ANY(%s) OR v.frame_id = ANY(%s)) AND v.status <> 'superseded'
            ORDER BY v.id""",
        (frames, frames),
    )
    for version_id in versions:  # step 2 for versions: the state machine (FN-REV-06)
        if transition(conn, version_id, Event.SUPERSEDE) is Status.SUPERSEDED:
            done.design_versions.append(str(version_id))
            _event(conn, who, "design.superseded", "design_version", version_id, case_id,
                   source, reason, now)  # fmt: skip
    return done


def _event(conn: psycopg.Connection[Any], who: Requester, kind: str, object_type: str,
           object_id: uuid.UUID, case_id: str, source: dict[str, str], reason: str,
           now: datetime) -> None:  # fmt: skip
    aud.append(conn, aud.AuditEvent(kind, who.user_id, who.role, object_type=object_type,
                                    object_id=str(object_id), case_id=case_id,
                                    ui_session_id=who.ui_session_id,
                                    summary_after={"superseded_by": source, "reason": reason}),
               now=now)  # fmt: skip


# --- gates ---------------------------------------------------------------------------------------


def _refuse(detail: str) -> ApiError:
    return ApiError("DEPENDENCY_SUPERSEDED", gates=[Gate("DEPENDENCY_SUPERSEDED", detail=detail)])


def ensure_version_current(conn: psycopg.Connection[Any], version_id: uuid.UUID) -> None:
    """404, or 409 DEPENDENCY_SUPERSEDED when the version or its frame is superseded."""
    row = conn.execute(
        """SELECT v.status, f.superseded_at FROM geometry.design_version v
             JOIN geometry.frame f ON f.id = v.frame_id WHERE v.id = %s""",
        (version_id,),
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    if row[0] == Status.SUPERSEDED.value:
        raise _refuse(f"design version {version_id}")
    if row[1] is not None:
        raise _refuse("frame")


def ensure_landmark_set_active(conn: psycopg.Connection[Any], landmark_set_id: uuid.UUID) -> None:
    """404, or 409 DEPENDENCY_SUPERSEDED for a superseded landmark set (FN-ANA-02)."""
    row = conn.execute("SELECT superseded_at FROM geometry.landmark_set WHERE id = %s",
                       (landmark_set_id,)).fetchone()  # fmt: skip
    if row is None:
        raise ApiError("NOT_FOUND")
    if row[0] is not None:
        raise _refuse(f"landmark set {landmark_set_id}")
