// Browser-side calls. Everything goes to this site's /api/*, which adds the session token.

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details?: Record<string, unknown>,
  ) {
    super(message);
  }
}

async function signOutAndGoToLogin() {
  await fetch("/api/auth/logout", { method: "POST" }).catch(() => undefined);
  // A full page load on purpose: it drops cached data and lets the proxy see the new cookie.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign("/login");
}

/** fetch + the API's error envelope. A 401 means the session ended: back to sign-in. */
export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData) && !headers.has("content-type")) {
    headers.set("content-type", "application/json");
  }
  const response = await fetch(`/api${path}`, { ...init, headers });
  if (response.status === 401 && path !== "/auth/login") {
    await signOutAndGoToLogin();
    throw new ApiError(401, "not_authenticated", "Your session ended. Sign in again.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const error = body?.error;
    throw new ApiError(
      response.status,
      error?.code ?? "unexpected_error",
      error?.message ?? `The request failed (${response.status}).`,
      error?.details,
    );
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const postJson = <T>(path: string, body: unknown) =>
  api<T>(path, { method: "POST", body: JSON.stringify(body) });

/** SWR fetcher: the key is the API path. */
export const fetcher = <T>(path: string) => api<T>(path);

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}
