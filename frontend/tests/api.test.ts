import { afterEach, describe, expect, it, vi } from "vitest";
import { acceptSession, api, ApiError, getAccessToken, refreshSession } from "@/lib/api";
import type { TokenResponse } from "@/types/api";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const token = (value: string) => ({ access_token: value }) as TokenResponse;

afterEach(() => { acceptSession(null); vi.unstubAllGlobals(); });

describe("api client", () => {
  it("shares one refresh between concurrent callers", async () => {
    const fetch = vi.fn(async () => json(200, token("new")));
    vi.stubGlobal("fetch", fetch);
    await Promise.all([refreshSession(), refreshSession(), refreshSession()]);
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("refreshes once and retries after a 401", async () => {
    acceptSession(token("old"));
    const seen: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/refresh")) return json(200, token("new"));
      const auth = (init?.headers as Record<string, string>).Authorization;
      seen.push(auth);
      return auth === "Bearer new" ? json(200, { ok: true }) : json(401, { error: { code: "unauthorized", message: "no" } });
    }));
    await expect(api("/auth/me")).resolves.toEqual({ ok: true });
    expect(seen).toEqual(["Bearer old", "Bearer new"]);
  });

  it("drops the session when the refresh is rejected", async () => {
    acceptSession(token("old"));
    vi.stubGlobal("fetch", vi.fn(async () => json(401, { error: { code: "session_expired", message: "Please sign in again" } })));
    await expect(api("/auth/me")).rejects.toBeInstanceOf(ApiError);
    expect(getAccessToken()).toBeNull();
  });
});
