// Shared by the route handlers and proxy.ts. No server-only imports here.

/** httpOnly cookie holding the reviewer's JWT. Browser JavaScript never reads it. */
export const TOKEN_COOKIE = "aeroproof_token";

/** compliance-api's base URL, seen from this server (never from the browser). */
export function apiUrl(): string {
  return (process.env.API_URL ?? "http://localhost:8000").replace(/\/$/, "");
}

/** The API's error envelope, for errors this server produces itself. */
export function errorResponse(status: number, code: string, message: string): Response {
  return Response.json({ error: { code, message, request_id: null } }, { status });
}
