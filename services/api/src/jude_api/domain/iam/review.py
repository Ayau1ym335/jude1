"""FN-IAM-06 Record quarterly account review (TSK-IAM-06-O; SEC-19, SD-10, TD-14).

Evidence that the clinic admin reviews the active accounts every quarter.

    GET  /api/v1/users/reviews             the reviews (newest first) and the review status
    POST /api/v1/users/reviews {comment?}  record a review of the active accounts as they are now

1. **Snapshot** the active accounts: id, display name, login, role, last sign-in (UTC).
2. **Store** the review with the reviewer and the UTC time (``governance.account_review``,
   immutable) and emit ``users.reviewed`` {review_id, accounts}; names and logins stay in the
   record, out of the audit summary.
3. **Status:** days since the last review; more than ``OVERDUE_AFTER_DAYS`` (92, FS) days, or no
   review yet, is *overdue*: the admin screens show the banner "account review overdue".

Clinic admin only. A POST carries an Idempotency-Key.
"""

from datetime import datetime
import math
from typing import Annotated, Any, Final
import uuid

from fastapi import APIRouter, Depends, Response
import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from jude_api.platform import aud
from jude_api.platform.authz import ActionCheck
from jude_api.platform.deps import Clock, Db, Requester
from jude_api.platform.idempotency import IDEMPOTENT_RESPONSES, IdempotentRequest
from jude_api.platform.schemas import ERROR_RESPONSES

OVERDUE_AFTER_DAYS: Final = 92  # FN-IAM-06 step 3 (a quarter plus a day)
SECONDS_PER_DAY: Final = 86_400

Admin = Annotated[Requester, Depends(ActionCheck("FN-IAM-06"))]


def snapshot(conn: psycopg.Connection[Any]) -> list[dict[str, Any]]:
    """Step 1: the active accounts, by login."""
    rows = conn.execute(
        """SELECT id, display_name, login, role, last_login_at FROM governance."user"
            WHERE active ORDER BY login"""
    ).fetchall()
    return [
        {"id": str(r[0]), "display_name": r[1], "login": r[2], "role": r[3],
         "last_login_at": None if r[4] is None else r[4].isoformat()}
        for r in rows
    ]  # fmt: skip


def record_review(conn: psycopg.Connection[Any], who: Requester, *, comment: str | None,
                  now: datetime) -> dict[str, Any]:  # fmt: skip
    """Step 2, in the caller's transaction."""
    users = snapshot(conn)
    note = comment.strip() if comment and comment.strip() else None
    review_id = uuid.uuid4()
    conn.execute(
        """INSERT INTO governance.account_review (id, reviewed_by, reviewed_at, comment, users)
           VALUES (%s, %s, %s, %s, %s)""",
        (review_id, who.user_id, now, note, Jsonb(users)),
    )
    aud.append(
        conn,
        aud.AuditEvent("users.reviewed", who.user_id, who.role, object_type="account_review",
                       object_id=str(review_id), ui_session_id=who.ui_session_id,
                       summary_after={"review_id": str(review_id), "accounts": len(users)}),
        now=now,
    )  # fmt: skip
    return {"review_id": str(review_id), "at_utc": now, "reviewer": str(who.user_id),
            "comment": note, "users": users}  # fmt: skip


def reviews(conn: psycopg.Connection[Any], now: datetime) -> dict[str, Any]:
    rows = conn.execute(
        """SELECT r.id, r.reviewed_at, r.reviewed_by, u.display_name, r.comment, r.users
             FROM governance.account_review r JOIN governance."user" u ON u.id = r.reviewed_by
            ORDER BY r.reviewed_at DESC"""
    ).fetchall()
    items = [{"review_id": str(r[0]), "at_utc": r[1], "reviewer": str(r[2]),
              "reviewer_name": r[3], "comment": r[4], "users": r[5]} for r in rows]  # fmt: skip
    last = items[0]["at_utc"] if items else None
    days = None if last is None else math.floor((now - last).total_seconds() / SECONDS_PER_DAY)
    return {"status": {"last_reviewed_at": last, "days_since": days,
                       "overdue": days is None or days > OVERDUE_AFTER_DAYS,
                       "overdue_after_days": OVERDUE_AFTER_DAYS},
            "reviews": items}  # fmt: skip


# --- the signed record (jude-admin account-review-record) -----------------------------------------


def load_review(conn: psycopg.Connection[Any], review_id: str | None) -> dict[str, Any] | None:
    """One stored review (the latest when ``review_id`` is None), with the reviewer's name."""
    where, params = ("WHERE r.id = %s", (review_id,)) if review_id else ("", ())
    row = conn.execute(
        f"""SELECT r.id, r.reviewed_at, r.reviewed_by, u.display_name, r.comment, r.users
              FROM governance.account_review r JOIN governance."user" u ON u.id = r.reviewed_by
              {where} ORDER BY r.reviewed_at DESC LIMIT 1""",  # noqa: S608 - fixed clause
        params,
    ).fetchone()
    if row is None:
        return None
    return {"review_id": str(row[0]), "at_utc": row[1], "reviewer": str(row[2]),
            "reviewer_name": row[3], "comment": row[4], "users": row[5]}  # fmt: skip


def _cell(value: Any) -> str:
    return "" if value is None else str(value).replace("|", "\\|").replace("\n", " ")


def render_record(review: dict[str, Any]) -> str:
    """The review as the record to file and sign (docs/runbooks/FN-IAM-06.md)."""
    at = review["at_utc"]
    when = at.strftime("%Y-%m-%d %H:%M UTC") if isinstance(at, datetime) else str(at)
    lines = [
        "# Account review record (FN-IAM-06, SEC-19)",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Review id | {review['review_id']} |",
        f"| Recorded at | {when} |",
        f"| Reviewer | {_cell(review['reviewer_name'])} ({review['reviewer']}) |",
        f"| Comment | {_cell(review['comment'])} |",
        f"| Active accounts | {len(review['users'])} |",
        "",
        "## Active accounts at the time of the review",
        "",
        "| Login | Name | Role | Last sign-in (UTC) | Still needed? (yes / no, action) |",
        "|---|---|---|---|---|",
    ]
    lines += [f"| {_cell(u['login'])} | {_cell(u['display_name'])} | {_cell(u['role'])} | "
              f"{_cell(u['last_login_at']) or 'none recorded'} |  |"
              for u in review["users"]]  # fmt: skip
    lines += [
        "",
        "## Findings and actions",
        "",
        "Accounts to deactivate or change, and when it was done (in the app, FN-IAM-05):",
        "",
        "-",
        "",
        "## Sign-off",
        "",
        "Clinic admin (name, signature, date):",
        "",
        "",
    ]
    return "\n".join(lines)


# --- routes --------------------------------------------------------------------------------------

router = APIRouter(prefix="/api/v1/users/reviews", responses=ERROR_RESPONSES)


class ReviewedAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    display_name: str
    login: str
    role: str
    last_login_at: str | None = Field(description="Last sign-in, UTC (null: none recorded)")


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_id: str
    at_utc: datetime
    reviewer: str
    reviewer_name: str | None = None
    comment: str | None
    users: list[ReviewedAccount]


class ReviewStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    last_reviewed_at: datetime | None
    days_since: int | None
    overdue: bool = Field(description="No review yet, or more than overdue_after_days days ago")
    overdue_after_days: int


class Reviews(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: ReviewStatus
    reviews: list[Review] = Field(description="Newest first")


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comment: str | None = Field(default=None, max_length=500)


@router.get("", response_model=Reviews)
def get_reviews(who: Admin, conn: Db, now: Clock, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return reviews(conn, now())


@router.post("", response_model=Review, status_code=201, responses=IDEMPOTENT_RESPONSES)
def post_review(body: ReviewRequest, who: Admin, idem: IdempotentRequest, conn: Db,
                now: Clock) -> Response:  # fmt: skip
    return idem.run(conn, lambda: record_review(conn, who, comment=body.comment, now=now()),
                    response_model=Review, status_code=201)  # fmt: skip
