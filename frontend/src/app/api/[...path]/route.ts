import { cookies } from "next/headers";
import type { NextRequest } from "next/server";

import { TOKEN_COOKIE, apiUrl, errorResponse } from "@/lib/session";

// Forwards the browser's /api/<path> to compliance-api's /<path>, adding the reviewer's JWT from
// the httpOnly cookie. Bodies stream through (manual uploads are up to 20 MB), and so do answers
// (the XLSX export). /internal/* is the worker's and never leaves this server.

const PASSED_RESPONSE_HEADERS = ["content-type", "content-disposition", "x-request-id"];

async function forward(request: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  if (path[0] === "internal") {
    return errorResponse(404, "not_found", "Not found");
  }
  const target = new URL(`${apiUrl()}/${path.map(encodeURIComponent).join("/")}`);
  target.search = request.nextUrl.search;

  const headers = new Headers({ accept: request.headers.get("accept") ?? "application/json" });
  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);
  const token = (await cookies()).get(TOKEN_COOKIE)?.value;
  if (token) headers.set("authorization", `Bearer ${token}`);

  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: request.method,
      headers,
      body: hasBody ? request.body : undefined,
      // @ts-expect-error: needed by Node's fetch to stream a request body; not in the DOM types
      duplex: "half",
      cache: "no-store",
      redirect: "manual",
    });
  } catch {
    return errorResponse(502, "api_unreachable", "The compliance API is not reachable.");
  }

  const out = new Headers();
  for (const name of PASSED_RESPONSE_HEADERS) {
    const value = upstream.headers.get(name);
    if (value) out.set(name, value);
  }
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

export { forward as GET, forward as POST, forward as PUT, forward as DELETE };
