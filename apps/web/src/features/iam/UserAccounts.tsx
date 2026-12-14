"use client";

// FN-IAM-05 user accounts (TSK-IAM-05-U; SEC-01, SEC-19, FR-130, IDR-08). The clinic admin
// creates named individual accounts with exactly one role, changes the role and deactivates or
// reactivates an account. Nothing here deletes an account (SEC-19). A deactivation is confirmed
// first: the account's sessions end and it can no longer log in, but it is kept. The list is
// re-read from the server after every change; refusals (LAST_ADMIN, LOGIN_TAKEN, ...) are the
// server's, shown with their gates. Passwords are never shown, kept after a submission or logged.
import { useEffect, useRef, useState, type FormEvent } from "react";

import type { ErrorResponse, JudeClient } from "@jude/contracts";

import { t, type MessageKey } from "../../i18n";
import { newIdempotencyKey } from "../cas/createCase";
import { DisplaySettingsNotice, DisplaySettingsProvider, Time } from "../uix/displaySettings";
import { GateList } from "../uix/GateList";
import {
  LOGIN_MAX_LENGTH,
  NAME_MAX_LENGTH,
  PASSWORD_MIN_LENGTH,
  ROLES,
  changeUser,
  createUser,
  length,
  listUsers,
  type Answer,
  type Change,
  type Role,
  type User,
} from "./users";

const ROLE_LABEL: Record<Role, MessageKey> = {
  technician: "iam.role.technician",
  clinic_admin: "iam.role.clinic_admin",
};

type Failure = { kind: "refused"; error: ErrorResponse } | { kind: "unavailable" } | null;

function FailureNotice({ failure }: { failure: Failure }) {
  if (failure?.kind === "refused") return <GateList error={failure.error} />;
  if (failure?.kind === "unavailable") return <p role="alert">{t("iam.users.unavailable")}</p>;
  return null;
}

function failureOf(answer: Answer<unknown>): Failure {
  return answer.kind === "ok" ? null : answer;
}

export function UserAccounts({ client }: { client: JudeClient }) {
  const [users, setUsers] = useState<Answer<User[]> | null>(null);
  const [reloads, setReloads] = useState(0);

  useEffect(() => {
    let live = true;
    void listUsers(client).then((answer) => {
      if (live) setUsers(answer);
    });
    return () => {
      live = false;
    };
  }, [client, reloads]);

  const reload = () => setReloads((n) => n + 1);
  if (users === null) return null;
  if (users.kind !== "ok") return <FailureNotice failure={users} />;
  return (
    <DisplaySettingsProvider client={client}>
      <section>
        <h1>{t("iam.users.title")}</h1>
        <DisplaySettingsNotice />
        <table>
          <thead>
            <tr>
              <th scope="col">{t("iam.users.name")}</th>
              <th scope="col">{t("iam.users.login")}</th>
              <th scope="col">{t("iam.users.role")}</th>
              <th scope="col">{t("iam.users.state")}</th>
              <th scope="col">{t("iam.users.createdAt")}</th>
            </tr>
          </thead>
          <tbody>
            {users.value.map((user) => (
              <UserRow key={user.id} client={client} user={user} onChanged={reload} />
            ))}
          </tbody>
        </table>
        <CreateUserForm client={client} onCreated={reload} />
      </section>
    </DisplaySettingsProvider>
  );
}

type RowProps = { client: JudeClient; user: User; onChanged: () => void };

function UserRow({ client, user, onChanged }: RowProps) {
  const [role, setRole] = useState<Role>(user.role);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure>(null);
  // One key per intended change, kept across retries of that same change (FN-API-01).
  const keys = useRef(new Map<string, string>());

  async function send(change: Change) {
    if (busy) return;
    const id = JSON.stringify(change);
    const key = keys.current.get(id) ?? newIdempotencyKey();
    keys.current.set(id, key);
    setBusy(true);
    setFailure(null);
    const answer = await changeUser(client, user.id, change, key);
    setBusy(false);
    setFailure(failureOf(answer));
    if (answer.kind === "ok") {
      keys.current.delete(id);
      setConfirming(false);
      onChanged();
    }
  }

  const label = `${user.display_name} (${user.login})`;
  return (
    <tr data-user={user.id} data-active={user.active}>
      <td>{user.display_name}</td>
      <td>{user.login}</td>
      <td>
        <select
          aria-label={`${t("iam.users.role")}: ${label}`}
          value={role}
          onChange={(e) => setRole(e.target.value as Role)}
          disabled={busy}
        >
          {ROLES.map((r) => (
            <option key={r} value={r}>
              {t(ROLE_LABEL[r])}
            </option>
          ))}
        </select>{" "}
        {role !== user.role && (
          <button type="button" onClick={() => send({ role })} disabled={busy}>
            {t("iam.users.applyRole")}
          </button>
        )}
      </td>
      <td>
        {t(user.active ? "iam.users.active" : "iam.users.inactive")}{" "}
        {user.active && !confirming && (
          <button type="button" onClick={() => setConfirming(true)} disabled={busy}>
            {t("iam.users.deactivate")}
          </button>
        )}
        {user.active && confirming && (
          <span role="group" aria-label={t("iam.users.deactivate")}>
            {t("iam.users.deactivateExplain")}{" "}
            <button type="button" onClick={() => send({ active: false })} disabled={busy}>
              {t("iam.users.deactivateConfirm")}
            </button>{" "}
            <button type="button" onClick={() => setConfirming(false)} disabled={busy}>
              {t("iam.users.cancel")}
            </button>
          </span>
        )}
        {!user.active && (
          <button type="button" onClick={() => send({ active: true })} disabled={busy}>
            {t("iam.users.reactivate")}
          </button>
        )}
        <FailureNotice failure={failure} />
      </td>
      <td>
        <Time at={user.created_at} />
      </td>
    </tr>
  );
}

type FormProps = { client: JudeClient; onCreated: () => void };

function CreateUserForm({ client, onCreated }: FormProps) {
  const [name, setName] = useState("");
  const [login, setLogin] = useState("");
  const [role, setRole] = useState<Role | "">(""); // no default role: the admin chooses one
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure>(null);
  const [created, setCreated] = useState<User | null>(null);
  const key = useRef(newIdempotencyKey());

  // A changed form is a different request: it gets a new key (a retry of the same form keeps it).
  function edit(set: (v: string) => void) {
    return (value: string) => {
      key.current = newIdempotencyKey();
      set(value);
    };
  }

  const ready =
    name.trim() !== "" &&
    length(name.trim()) <= NAME_MAX_LENGTH &&
    login.trim() !== "" &&
    length(login.trim()) <= LOGIN_MAX_LENGTH &&
    role !== "" &&
    length(password) >= PASSWORD_MIN_LENGTH;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !ready) return;
    setBusy(true);
    setFailure(null);
    setCreated(null);
    const body = { display_name: name.trim(), login: login.trim(), role, password };
    const answer = await createUser(client, body, key.current);
    setBusy(false);
    setFailure(failureOf(answer));
    if (answer.kind === "ok") {
      key.current = newIdempotencyKey(); // the next submission is a new account
      setCreated(answer.value);
      setName("");
      setLogin("");
      setRole("");
      setPassword("");
      onCreated();
    }
  }

  return (
    <form onSubmit={submit} noValidate aria-labelledby="create-user-title">
      <h2 id="create-user-title">{t("iam.users.createTitle")}</h2>
      <label htmlFor="user-name">{t("iam.users.name")}</label>
      <input
        id="user-name"
        autoComplete="off"
        value={name}
        onChange={(e) => edit(setName)(e.target.value)}
      />
      <label htmlFor="user-login">{t("iam.users.login")}</label>
      <input
        id="user-login"
        autoComplete="off"
        value={login}
        onChange={(e) => edit(setLogin)(e.target.value)}
        aria-describedby="user-login-hint"
      />
      <p id="user-login-hint">{t("iam.users.loginHint")}</p>
      <label htmlFor="user-role">{t("iam.users.role")}</label>
      <select
        id="user-role"
        value={role}
        onChange={(e) => edit((v) => setRole(v as Role))(e.target.value)}
      >
        <option value="">{t("iam.users.chooseRole")}</option>
        {ROLES.map((r) => (
          <option key={r} value={r}>
            {t(ROLE_LABEL[r])}
          </option>
        ))}
      </select>
      <label htmlFor="user-password">{t("iam.users.password")}</label>
      <input
        id="user-password"
        type="password"
        autoComplete="new-password"
        value={password}
        onChange={(e) => edit(setPassword)(e.target.value)}
        aria-describedby="user-password-hint"
      />
      <p id="user-password-hint">
        {t("iam.users.passwordHint")} {PASSWORD_MIN_LENGTH}
      </p>
      <button type="submit" disabled={busy || !ready}>
        {busy ? t("iam.users.creating") : t("iam.users.create")}
      </button>
      <FailureNotice failure={failure} />
      {created !== null && (
        <p role="status" data-created={created.id}>
          {t("iam.users.created")} {created.display_name} ({created.login})
        </p>
      )}
    </form>
  );
}
