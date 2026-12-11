import { cookies } from "next/headers";

import { TOKEN_COOKIE, apiUrl, errorResponse, forbiddenOrigin, originAllowed } from "@/lib/session";

// Logs in at compliance-api and keeps the JWT in an httpOnly cookie that lives as long as the
// token (12 h). The token is never returned to the browser.
export async function POST(request: Request) {
  if (!originAllowed(request.headers)) return forbiddenOrigin();
  let upstream: Response;
  try {
    upstream = await fetch(`${apiUrl()}/auth/login`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: await request.text(),
      cache: "no-store",
    });
  } catch {
    return errorResponse(502, "api_unreachable", "The compliance API is not reachable.");
  }
  const data = await upstream.json().catch(() => null);
  if (!upstream.ok || !data?.access_token) {
    return data
      ? Response.json(data, { status: upstream.status })
      : errorResponse(upstream.status, "login_failed", "Sign-in failed.");
  }

  (await cookies()).set(TOKEN_COOKIE, data.access_token, {
    httpOnly: true,
    sameSite: "lax",
    // true behind CloudFront (HTTPS, decisions R23); false on the local stack and the SSM-tunnel container
    secure: process.env.COOKIE_SECURE === "true",
    path: "/",
    maxAge: data.expires_in,
  });
  return Response.json({ ok: true });
}
