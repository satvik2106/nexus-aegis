import type { TokenResponse } from "@/types/api";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: { field: string; message: string }[]) {
    super(message);
  }
}

// The access token lives in memory only; the refresh token is an HttpOnly cookie.
let accessToken: string | null = null;
let onSession: (session: TokenResponse | null) => void = () => {};
let inFlight: Promise<boolean> | null = null;

export const getAccessToken = () => accessToken;
export const setSessionListener = (listener: typeof onSession) => { onSession = listener; };

export function acceptSession(session: TokenResponse | null) {
  accessToken = session?.access_token ?? null;
  onSession(session);
}

async function parse(response: Response) {
  if (response.status === 204) return undefined;
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const error = body?.error;
    throw new ApiError(response.status, error?.code ?? "network_error",
      error?.message ?? `Request failed (${response.status})`, error?.details ?? undefined);
  }
  return body;
}

async function doRefresh(): Promise<boolean> {
  try {
    const response = await fetch("/api/v1/auth/refresh", { method: "POST" });
    acceptSession((await parse(response)) as TokenResponse);
    return true;
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) { acceptSession(null); return false; }
    throw error;
  }
}

/**
 * Refresh tokens are single use and reuse ends the session, so refreshes must never overlap:
 * one promise per tab, plus a Web Lock across tabs.
 */
export function refreshSession(): Promise<boolean> {
  inFlight ??= (navigator.locks
    ? navigator.locks.request("nexus-refresh", doRefresh)
    : doRefresh()
  ).finally(() => { inFlight = null; }) as Promise<boolean>;
  return inFlight;
}

export async function api<T = void>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  const send = () => fetch(`/api/v1${path}`, {
    method: init.method ?? "GET",
    headers: {
      ...(init.body !== undefined && { "Content-Type": "application/json" }),
      ...(accessToken && { Authorization: `Bearer ${accessToken}` }),
    },
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
  });
  let response = await send();
  if (response.status === 401 && accessToken && (await refreshSession())) response = await send();
  return (await parse(response)) as T;
}
