// FN-IAM-06 quarterly account review, client side (TSK-IAM-06-O; SEC-19, SD-10).
//
//   GET  /api/v1/users/reviews             the reviews (newest first) and the status
//   POST /api/v1/users/reviews {comment?}  record a review of the active accounts as they are
// Clinic admin only. The status says how many days have passed since the last review; more than
// 92 (or none yet) is overdue. A POST carries an Idempotency-Key.
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type Reviews = components["schemas"]["Reviews"];
export type Review = components["schemas"]["Review"];
export const COMMENT_MAX = 500; // the server's limit, in characters

export type Answer<T> =
  { kind: "ok"; value: T } | { kind: "refused"; error: ErrorResponse } | { kind: "unavailable" };

async function answer<T>(call: () => Promise<{ data?: T; error?: unknown }>): Promise<Answer<T>> {
  try {
    const { data, error } = await call();
    if (data) return { kind: "ok", value: data };
    if (error && typeof error === "object" && "error" in error) {
      return { kind: "refused", error: error as ErrorResponse };
    }
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}

export function fetchReviews(client: JudeClient): Promise<Answer<Reviews>> {
  return answer(() => client.GET("/api/v1/users/reviews"));
}

export function recordReview(
  client: JudeClient,
  comment: string,
  key: string,
): Promise<Answer<Review>> {
  const note = comment.trim();
  return answer(() =>
    client.POST("/api/v1/users/reviews", {
      body: note === "" ? {} : { comment: note },
      params: { header: { "Idempotency-Key": key } },
    }),
  );
}
