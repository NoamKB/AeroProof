import { apiUrl, errorResponse, forbiddenOrigin, originAllowed } from "@/lib/session";

// The public /health: compliance-api's answer (status and the deployed commit), so CD's public
// check keeps working once only the frontend port is open.
export async function GET(request: Request) {
  if (!originAllowed(request.headers)) return forbiddenOrigin();
  try {
    const upstream = await fetch(`${apiUrl()}/health`, { cache: "no-store" });
    return new Response(upstream.body, {
      status: upstream.status,
      headers: { "content-type": upstream.headers.get("content-type") ?? "application/json" },
    });
  } catch {
    return errorResponse(502, "api_unreachable", "The compliance API is not reachable.");
  }
}
