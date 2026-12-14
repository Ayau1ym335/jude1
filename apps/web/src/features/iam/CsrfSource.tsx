"use client";

// Makes the session's CSRF token available to every API client on every page (SEC-20): the
// root layout renders this, so session.ts registers its token source before any page code
// sends a request, also after a reload on a page that never signs in itself.
import { registerCsrfTokenSource } from "./session";

registerCsrfTokenSource();

export function CsrfSource() {
  return null;
}
