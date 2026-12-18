"use client";

// FN-IAM-06 quarterly account review (TSK-IAM-06-O; SEC-19, SD-10). The clinic admin sees how
// long ago the active accounts were last reviewed, with the banner "account review overdue"
// after 92 days (or while none has been recorded), reviews the list on this page and records
// the review; the server stores the snapshot of the active accounts. Earlier reviews are listed.
import { useEffect, useRef, useState } from "react";

import type { JudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { newIdempotencyKey } from "../cas/createCase";
import { DisplaySettingsProvider, Time } from "../uix/displaySettings";
import { GateList } from "../uix/GateList";
import { COMMENT_MAX, fetchReviews, recordReview, type Answer, type Reviews } from "./reviews";

export function AccountReview({ client }: { client: JudeClient }) {
  const [view, setView] = useState<Answer<Reviews> | null>(null);
  const [reloads, setReloads] = useState(0);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Answer<unknown> | null>(null);
  const keys = useRef(new Map<string, string>());

  useEffect(() => {
    let live = true;
    void fetchReviews(client).then((next) => {
      if (live) setView(next);
    });
    return () => {
      live = false;
    };
  }, [client, reloads]);

  if (view === null) return null;
  if (view.kind === "refused") return <GateList error={view.error} />;
  if (view.kind === "unavailable") return <p role="alert">{t("iam.review.unavailable")}</p>;
  const { status, reviews } = view.value;
  const tooLong = Array.from(comment.trim()).length > COMMENT_MAX;

  async function submit() {
    if (busy || tooLong) return;
    const intent = comment.trim();
    const key = keys.current.get(intent) ?? newIdempotencyKey();
    keys.current.set(intent, key);
    setBusy(true);
    setFailure(null);
    const result = await recordReview(client, comment, key);
    setBusy(false);
    if (result.kind === "ok") {
      keys.current.delete(intent);
      setComment("");
      setReloads((n) => n + 1);
    } else {
      setFailure(result);
    }
  }

  return (
    <DisplaySettingsProvider client={client}>
      <section aria-labelledby="account-review-title" data-overdue={status.overdue}>
        <h2 id="account-review-title">{t("iam.review.title")}</h2>
        {status.overdue && (
          <p role="alert" data-banner="account-review-overdue">
            {t("iam.review.overdue")}
          </p>
        )}
        <p role="status">
          {status.days_since === null
            ? t("iam.review.never")
            : `${t("iam.review.daysSince")} ${status.days_since}`}
        </p>
        <p>
          {t("iam.review.explain")} {status.overdue_after_days}
        </p>
        <label htmlFor="account-review-comment">{t("iam.review.comment")}</label>
        <textarea
          id="account-review-comment"
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          aria-invalid={tooLong}
        />
        {tooLong && (
          <p role="alert">
            {t("iam.review.commentTooLong")} {COMMENT_MAX}
          </p>
        )}
        <button type="button" onClick={submit} disabled={busy || tooLong}>
          {t("iam.review.record")}
        </button>
        {failure?.kind === "refused" && <GateList error={failure.error} />}
        {failure?.kind === "unavailable" && <p role="alert">{t("iam.review.unavailable")}</p>}
        {reviews.length > 0 && (
          <table>
            <thead>
              <tr>
                <th scope="col">{t("iam.review.when")}</th>
                <th scope="col">{t("iam.review.by")}</th>
                <th scope="col">{t("iam.review.accounts")}</th>
                <th scope="col">{t("iam.review.comment")}</th>
              </tr>
            </thead>
            <tbody>
              {reviews.map((r) => (
                <tr key={r.review_id} data-review={r.review_id}>
                  <td>
                    <Time at={r.at_utc} />
                  </td>
                  <td>{r.reviewer_name ?? r.reviewer}</td>
                  <td>{r.users.length}</td>
                  <td>{r.comment ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </DisplaySettingsProvider>
  );
}
