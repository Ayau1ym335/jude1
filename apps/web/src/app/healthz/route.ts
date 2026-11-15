// Liveness endpoint for the web container healthcheck (XC-FND-02).
export const dynamic = "force-dynamic";

export function GET(): Response {
  return Response.json({ status: "ok", service: "web" });
}
