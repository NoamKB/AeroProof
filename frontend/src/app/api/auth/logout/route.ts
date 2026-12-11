import { cookies } from "next/headers";

import { TOKEN_COOKIE, forbiddenOrigin, originAllowed } from "@/lib/session";

export async function POST(request: Request) {
  if (!originAllowed(request.headers)) return forbiddenOrigin();
  (await cookies()).delete(TOKEN_COOKIE);
  return Response.json({ ok: true });
}
