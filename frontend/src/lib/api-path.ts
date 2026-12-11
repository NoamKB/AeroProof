// Which compliance-api URL the browser's /api/<segments> may reach. Pure (no Next imports), so
// `npm test` runs it directly with Node.

/**
 * The compliance-api URL for /api/<segments>?<search>, or null when the path must not be forwarded.
 *
 * Next.js hands the catch-all route its segments already decoded, so one segment can hold "/",
 * "\" or be "." / "..". `new URL` would then resolve dot segments (also written %2e) and could turn
 * /api/runs/../internal/search into the API's /internal/search. So: reject such segments, build the
 * URL, and check the final path itself: /internal/* is the worker's and never leaves this server.
 */
export function apiTarget(apiBase: string, segments: string[], search: string): URL | null {
  if (segments.length === 0) return null;
  for (const segment of segments) {
    if (
      segment === "" ||
      segment === "." ||
      segment === ".." ||
      segment.includes("/") ||
      segment.includes("\\")
    ) {
      return null;
    }
  }

  const base = new URL(apiBase);
  const target = new URL(`${base.origin}/${segments.map(encodeURIComponent).join("/")}`);
  const path = target.pathname.toLowerCase();
  if (target.origin !== base.origin || path === "/internal" || path.startsWith("/internal/")) {
    return null;
  }
  target.search = search;
  return target;
}
