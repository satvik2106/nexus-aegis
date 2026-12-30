"use client";

import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { acceptSession, api, refreshSession, setSessionListener } from "./api";
import type { Session, TokenResponse } from "@/types/api";

interface AuthState {
  session: Session | null;
  status: "loading" | "ready" | "error";
  can: (permission: string) => boolean;
  signIn: (path: string, body: unknown) => Promise<void>;
  signOut: () => Promise<void>;
  reload: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [status, setStatus] = useState<AuthState["status"]>("loading");
  const queries = useQueryClient();

  useEffect(() => {
    setSessionListener(setSession);
    refreshSession().then(() => setStatus("ready"), () => setStatus("error"));
  }, []);

  const signIn = useCallback(async (path: string, body: unknown) => {
    const result = await api<TokenResponse>(path, { method: "POST", body });
    queries.clear(); // never show one organization's cached data to another
    acceptSession(result);
  }, [queries]);

  const signOut = useCallback(async () => {
    try { await api("/auth/logout", { method: "POST" }); } finally { queries.clear(); acceptSession(null); }
  }, [queries]);

  const reload = useCallback(async () => {
    const next = await api<Session>("/auth/me");
    setSession(next);
  }, []);

  const can = useCallback((p: string) => session?.permissions.includes(p) ?? false, [session]);

  return <AuthContext value={{ session, status, can, signIn, signOut, reload }}>{children}</AuthContext>;
}

export function useAuth() {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}
