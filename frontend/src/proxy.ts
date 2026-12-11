import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

import { TOKEN_COOKIE, forbiddenOrigin, originAllowed } from "@/lib/session";

// Pages need a session: without the cookie, go to /login. /api and /health are left alone (the API
// answers 401 itself), and so are uploads: proxy.ts would buffer bodies (10 MB limit); their route
// handlers check the CloudFront origin header themselves.
export function proxy(request: NextRequest) {
  if (!originAllowed(request.headers)) return forbiddenOrigin();
  const signedIn = request.cookies.has(TOKEN_COOKIE);
  if (request.nextUrl.pathname === "/login") {
    return signedIn ? NextResponse.redirect(new URL("/runs", request.url)) : NextResponse.next();
  }
  if (!signedIn) {
    return NextResponse.redirect(new URL("/login", request.url));
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!api|health|_next|favicon.ico).*)"],
};
