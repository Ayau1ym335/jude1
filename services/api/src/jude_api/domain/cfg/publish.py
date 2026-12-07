"""FN-CFG-02 Publish configuration version (TSK-CFG-02-B; FR-140, FR-141, DATA-11, SEC-17;
ALG-55, DEC-020, IDR-32).

Publishing turns the open draft into version n+1, in one transaction:

1. **Checks.** The draft's revision must match If-Match (FN-API-01). The draft must still
   satisfy config/1 (422 CONFIG_SCHEMA), must not be test_only in production (422
   TEST_ONLY_VALUE), and must name both privacy records if it enables real patient data
   (422 PRIVACY_RECORD_REQUIRED, FN-CFG-08). The version it was copied from must still be
   the active one; another publication in between answers 409 VERSION_CONFLICT.
2. **Diff:** ``{section: {"from": old, "to": new}}`` for every changed section (``from`` is
   NOT_SET when nothing was active). diff_sha = SHA-256(JCS(diff)), RFC 8785 (ALG-55).
3. **Controlled change:** the diff touches review_checklist, quality_gate, coverage_check,
   plausible_bbox_mm, magnitude_ranges_mm, positive_base, export_frame, reimport_tolerance_mm,
   real_patient_data_enabled, or privacy_records. (privacy_records holds the two record IDs
   that belong to real_patient_data_enabled.)
4. **Second person** (DEC-020, optional): when the active version has
   second_person_config_approval = true, a controlled change is stored as
   ``pending_approval``. The active version stays active until another user approves it
   (FN-CFG-03), which needs ``base_version`` (the version active at publication) to still be
   active. Otherwise version n+1 becomes active and the previous active version
   ``superseded``. A controlled change records controlled_last_changed_by / at.
5. **Re-approval (FR-141, rule G-07):** when a controlled change becomes active, every
   approval under an older configuration version without a released export gets
   ``reapproval_required``. Exporting it then answers 409 REAPPROVAL_REQUIRED (gate E4).
6. **Audit:** one ``config.published`` event with the version, diff_sha, controlled flag and
   state. The draft is removed.
"""

from datetime import datetime
import hashlib
from typing import Any, Final

import psycopg
from psycopg.types.json import Jsonb

from jude_api.domain.cfg.schema import NOT_SET, SECTIONS, problems
from jude_api.platform import aud
from jude_api.platform.errors import ApiError, Gate
from jude_api.platform.iam import Requester
from jude_api.platform.idempotency import ensure_version
from jude_platform.jcs import jcs_bytes

CONTROLLED: Final = frozenset(
    {
        "review_checklist",
        "quality_gate",
        "coverage_check",
        "plausible_bbox_mm",
        "magnitude_ranges_mm",
        "positive_base",
        "export_frame",
        "reimport_tolerance_mm",
        "real_patient_data_enabled",
        "privacy_records",
    }
)


def diff(active: dict[str, Any] | None, draft: dict[str, Any]) -> dict[str, Any]:
    """Changed sections as {name: {"from", "to"}}, in section order."""
    before = active["sections"] if active else {name: NOT_SET for name in SECTIONS}
    after = draft["sections"]
    return {
        name: {"from": before.get(name, NOT_SET), "to": after[name]}
        for name in SECTIONS
        if before.get(name, NOT_SET) != after[name]
    }


def diff_sha(changes: dict[str, Any]) -> str:
    return hashlib.sha256(jcs_bytes(changes)).hexdigest()


def flag_reapprovals(conn: psycopg.Connection[Any], version: int) -> int:
    """Step 5 (FR-141, G-07): approvals under an older version without a released export."""
    return conn.execute(
        """
        UPDATE governance.approval a SET reapproval_required = true
         WHERE a.config_version < %s AND NOT a.reapproval_required
           AND NOT EXISTS (SELECT 1 FROM governance.export e
                            WHERE e.approval_id = a.id AND e.released)
        """,
        (version,),
    ).rowcount


def _privacy_problems(document: dict[str, Any]) -> list[str]:
    s = document["sections"]
    if s["real_patient_data_enabled"] is True and s["privacy_records"] == NOT_SET:
        return ["/sections/privacy_records"]
    return []


def publish(
    conn: psycopg.Connection[Any],
    who: Requester,
    *,
    expected_revision: int | None,
    comment: str | None,
    environment: str,
    now: datetime,
) -> dict[str, Any]:
    draft = conn.execute(
        "SELECT id, base_version, document, revision FROM governance.config_draft FOR UPDATE"
    ).fetchone()
    if draft is None:
        raise ApiError("NOT_FOUND")
    draft_id, base_version, document, revision = draft
    ensure_version(expected_revision, revision)
    if environment == "production" and document.get("test_only") is True:
        raise ApiError("TEST_ONLY_VALUE", gates=[Gate("TEST_ONLY_VALUE", detail="/test_only")])
    found = problems(document)
    if found:
        raise ApiError("CONFIG_SCHEMA", gates=[Gate("CONFIG_SCHEMA", detail=p) for p in found])
    missing = _privacy_problems(document)
    if missing:
        raise ApiError(
            "PRIVACY_RECORD_REQUIRED",
            gates=[Gate("PRIVACY_RECORD_REQUIRED", detail=p) for p in missing],
        )

    conn.execute("LOCK TABLE governance.config_version IN SHARE ROW EXCLUSIVE MODE")
    active = conn.execute(
        "SELECT version, document FROM governance.config_version WHERE state = 'active'"
    ).fetchone()
    if (active[0] if active else None) != base_version:
        raise ApiError("VERSION_CONFLICT")  # another publication since this draft was made
    active_doc = active[1] if active else None
    changes = diff(active_doc, document)
    sha = diff_sha(changes)
    controlled = bool(CONTROLLED & set(changes))
    second_person = bool(
        active_doc and active_doc["sections"]["second_person_config_approval"] is True
    )
    state = "pending_approval" if controlled and second_person else "active"
    row = conn.execute(
        "SELECT coalesce(max(version), 0) + 1 FROM governance.config_version"
    ).fetchone()
    assert row is not None  # noqa: S101 - an aggregate always returns a row
    version = int(row[0])
    if state == "active" and active is not None:
        conn.execute(
            "UPDATE governance.config_version SET state = 'superseded' WHERE version = %s",
            (active[0],),
        )
    conn.execute(
        """
        INSERT INTO governance.config_version
               (version, base_version, document, test_only, state, diff, diff_sha, controlled,
                controlled_last_changed_by, controlled_last_changed_at, comment, published_by,
                published_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            version,
            base_version,
            Jsonb(document),
            bool(document["test_only"]),
            state,
            Jsonb(changes),
            sha,
            controlled,
            who.user_id if controlled else None,
            now if controlled else None,
            comment,
            who.user_id,
            now,
        ),
    )
    flagged = flag_reapprovals(conn, version) if controlled and state == "active" else 0
    conn.execute("DELETE FROM governance.config_draft WHERE id = %s", (draft_id,))
    summary = {
        "version": version,
        "state": state,
        "diff_sha": sha,
        "controlled": controlled,
        "changed_sections": sorted(changes),
        "reapproval_flagged": flagged,
    }
    aud.append(
        conn,
        aud.AuditEvent(
            "config.published",
            who.user_id,
            who.role,
            object_type="config_version",
            object_id=str(version),
            object_version=version,
            ui_session_id=who.ui_session_id,
            summary_after=summary,
        ),
        now=now,
    )
    return summary
