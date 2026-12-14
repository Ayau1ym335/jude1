"use client";

// FN-CFG-02 publish the configuration draft (TSK-CFG-02-U; FR-140, FR-141, DATA-11, SEC-17;
// DEC-020, IDR-32). Two steps: the technician asks to publish, reads what publishing does and
// confirms, with an optional comment. What the server decided is then shown as it answered:
// the new version, whether it is in force or waits for a second person, whether the change is
// controlled, the changed sections, the diff hash and how many approvals now need re-approval.
import { useRef, useState } from "react";

import type { ErrorResponse, JudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { newIdempotencyKey } from "../cas/createCase";
import { GateList } from "../uix/GateList";
import { COMMENT_MAX, publishDraft, type Draft, type Published } from "./config";
import { placeLabel, sectionLabel } from "./labels";

type Props = {
  client: JudeClient;
  draft: Draft;
  onPublished: (published: Published) => void;
  onReload: () => void;
};

export function PublishDraft({ client, draft, onPublished, onReload }: Props) {
  const [asking, setAsking] = useState(false);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<ErrorResponse | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const keys = useRef(new Map<string, string>()); // per (revision, comment), kept on retry

  const tooLong = Array.from(comment.trim()).length > COMMENT_MAX;
  const changed = draft.changed_sections;

  async function confirm() {
    if (busy || tooLong) return;
    const intent = `${draft.revision}:${comment.trim()}`;
    const key = keys.current.get(intent) ?? newIdempotencyKey();
    keys.current.set(intent, key);
    setBusy(true);
    setRefused(null);
    setUnavailable(false);
    const answer = await publishDraft(client, comment, draft.revision, key);
    setBusy(false);
    if (answer.kind === "ok") onPublished(answer.value);
    else if (answer.kind === "refused") setRefused(answer.error);
    else setUnavailable(true);
  }

  const pointers = refused?.gates.map((g) => g.detail).filter((d): d is string => !!d) ?? [];

  return (
    <section aria-labelledby="cfg-publish-title">
      <h2 id="cfg-publish-title">{t("cfg.publish.title")}</h2>
      {changed.length === 0 ? (
        <p role="status">{t("cfg.publish.noChanges")}</p>
      ) : (
        <>
          <p>{t("cfg.publish.changed")}</p>
          <ul aria-label={t("cfg.publish.changed")}>
            {changed.map((name) => (
              <li key={name} data-changed={name}>
                {sectionLabel(name)}
              </li>
            ))}
          </ul>
        </>
      )}
      {!asking ? (
        <button type="button" onClick={() => setAsking(true)}>
          {t("cfg.publish.ask")}
        </button>
      ) : (
        <div role="group" aria-label={t("cfg.publish.ask")}>
          <p>{t("cfg.publish.explain")}</p>
          <label htmlFor="cfg-publish-comment">{t("cfg.publish.comment")}</label>
          <textarea
            id="cfg-publish-comment"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            aria-invalid={tooLong}
          />
          {tooLong && (
            <p role="alert">
              {t("cfg.publish.commentTooLong")} {COMMENT_MAX}
            </p>
          )}
          <button type="button" onClick={confirm} disabled={busy || tooLong}>
            {busy ? t("cfg.publish.publishing") : t("cfg.publish.confirm")}
          </button>{" "}
          <button type="button" onClick={() => setAsking(false)} disabled={busy}>
            {t("cfg.cancel")}
          </button>
        </div>
      )}
      {refused !== null && (
        <>
          <GateList error={refused} />
          {pointers.length > 0 && (
            <ul aria-label={t("cfg.refusedPlaces")}>
              {pointers.map((p) => (
                <li key={p} data-refused={p}>
                  {placeLabel(p)}
                </li>
              ))}
            </ul>
          )}
          {refused.error === "VERSION_CONFLICT" && (
            <button type="button" onClick={onReload}>
              {t("cfg.reload")}
            </button>
          )}
        </>
      )}
      {unavailable && <p role="alert">{t("cfg.unavailable")}</p>}
    </section>
  );
}

export function PublishedVersion({ published }: { published: Published }) {
  const pending = published.state === "pending_approval";
  return (
    <section aria-labelledby="cfg-published-title" data-state={published.state}>
      <h2 id="cfg-published-title">
        {t("cfg.published.title")} {published.version}
      </h2>
      <p role="status">{t(pending ? "cfg.published.pending" : "cfg.published.active")}</p>
      {pending && <a href="/config/versions">{t("cfg.versions.link")}</a>}
      <dl>
        <dt>{t("cfg.published.controlled")}</dt>
        <dd data-controlled={published.controlled}>
          {t(published.controlled ? "cfg.yes" : "cfg.no")}
        </dd>
        <dt>{t("cfg.publish.changed")}</dt>
        <dd>{published.changed_sections.map(sectionLabel).join(", ")}</dd>
        <dt>{t("cfg.published.diffSha")}</dt>
        <dd>
          <code>{published.diff_sha}</code>
        </dd>
        <dt>{t("cfg.published.reapproval")}</dt>
        <dd data-reapproval={published.reapproval_flagged}>{published.reapproval_flagged}</dd>
      </dl>
    </section>
  );
}
