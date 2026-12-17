// FN-IAM-05 manage user accounts, client side (TSK-IAM-05-U; SEC-01, SEC-19, FR-130, IDR-08).
//
// Clinic admin only (the server refuses anyone else with ROLE_FORBIDDEN).
//   GET   /api/v1/users             the accounts, without any credential
//   POST  /api/v1/users             a named individual account with one role and an initial
//                                   password (stored by the server only as argon2id)
//   PATCH /api/v1/users/{user_id}   role and/or active; a deactivation ends every session of
//                                   the account and its next login gets 401
// There is no delete (SEC-19): accounts are deactivated, never removed. The server refuses a
// change that would leave no active clinic admin (LAST_ADMIN).
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type User = components["schemas"]["User"];
export type Role = User["role"];
export const ROLES: readonly Role[] = ["technician", "clinic_admin"];
// The server's limits (jude_api.domain.iam.users); it refuses anything outside them.
export const PASSWORD_MIN_LENGTH = 12;
export const LOGIN_MAX_LENGTH = 64;
export const NAME_MAX_LENGTH = 128;

export type Answer<T> =
  { kind: "ok"; value: T } | { kind: "refused"; error: ErrorResponse } | { kind: "unavailable" };

function refusal(error: unknown): ErrorResponse | null {
  return error && typeof error === "object" && "error" in error ? (error as ErrorResponse) : null;
}

export async function listUsers(client: JudeClient): Promise<Answer<User[]>> {
  try {
    const { data, error } = await client.GET("/api/v1/users");
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}

export type NewUser = { display_name: string; login: string; role: Role; password: string };

export async function createUser(
  client: JudeClient,
  body: NewUser,
  idempotencyKey: string,
): Promise<Answer<User>> {
  try {
    const { data, error } = await client.POST("/api/v1/users", {
      body,
      params: { header: { "Idempotency-Key": idempotencyKey } },
    });
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // as above
  }
  return { kind: "unavailable" };
}

export type Change = { role?: Role; active?: boolean };

export async function changeUser(
  client: JudeClient,
  userId: string,
  body: Change,
  idempotencyKey: string,
): Promise<Answer<User>> {
  try {
    const { data, error } = await client.PATCH("/api/v1/users/{user_id}", {
      body,
      params: { path: { user_id: userId }, header: { "Idempotency-Key": idempotencyKey } },
    });
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // as above
  }
  return { kind: "unavailable" };
}

/** Characters as the server counts them (code points, not UTF-16 units). */
export function length(value: string): number {
  return Array.from(value).length;
}
