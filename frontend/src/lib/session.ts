// Shared by the route handlers and proxy.ts. No server-only imports here.

/** httpOnly cookie holding the reviewer's JWT. Browser JavaScript never reads it. */
export const TOKEN_COOKIE = "aeroproof_token";

/** compliance-api's base URL, seen from this server (never from the browser). */
export function apiUrl(): string {
  return (process.env.API_URL ?? "http://localhost:8000").replace(/\/$/, "");
}

/** Header CloudFront adds to every request it sends to this server (decisions R23). */
export const ORIGIN_HEADER = "x-origin-verify";

/**
 * Whether a request may be served: it carries ORIGIN_VERIFY_SECRET in ORIGIN_HEADER, so it came
 * through our CloudFront distribution. Without the variable (local stack, the SSM-tunnel
 * container bound to the server's 127.0.0.1) every request is allowed.
 */
export function originAllowed(headers: Headers): boolean {
  const secret = process.env.ORIGIN_VERIFY_SECRET ?? "";
  if (!secret) return true;
  const sent = headers.get(ORIGIN_HEADER) ?? "";
  // Compare every character, so the time taken does not reveal how much of the secret matched
  let diff = sent.length ^ secret.length;
  for (let i = 0; i < secret.length; i++) {
    diff |= secret.charCodeAt(i) ^ sent.charCodeAt(i % Math.max(sent.length, 1));
  }
  return diff === 0;
}

/** The API's error envelope, for errors this server produces itself. */
export function errorResponse(status: number, code: string, message: string): Response {
  return Response.json({ error: { code, message, request_id: null } }, { status });
}

/** The answer to a request that did not come through our CloudFront distribution. */
export function forbiddenOrigin(): Response {
  return errorResponse(403, "forbidden", "Forbidden");
}
