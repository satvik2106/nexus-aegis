"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { getAccessToken, refreshSession } from "@/lib/api";

export type LiveState = "connecting" | "live" | "offline";

/** Subscribes to the collector's ticks and refreshes telemetry queries as data arrives. */
export function useLiveTelemetry(enabled: boolean): LiveState {
  const queries = useQueryClient();
  const [state, setState] = useState<LiveState>("connecting");

  useEffect(() => {
    if (!enabled) return;
    let socket: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout>;
    let attempt = 0;
    let stopped = false;

    const connect = () => {
      const scheme = window.location.protocol === "https:" ? "wss" : "ws";
      socket = new WebSocket(`${scheme}://${window.location.host}/api/v1/ws`);
      socket.onopen = () => socket?.send(JSON.stringify({ token: getAccessToken() }));
      socket.onmessage = (message) => {
        const data = JSON.parse(message.data);
        if (data.type === "ready") { attempt = 0; setState("live"); }
        const changed: Record<string, string[]> = {
          incident: ["incidents", "incident"], agent: ["run", "incident"], run: ["run", "incident", "governance"],
          approval: ["approvals", "incident", "incidents", "plans", "plan"],
        };
        for (const key of changed[data.type] ?? []) queries.invalidateQueries({ queryKey: [key] });
        if (data.type === "tick") {
          for (const key of ["services", "overview", "events", "metrics", "logs", "traces"]) {
            queries.invalidateQueries({ queryKey: [key] });
          }
        }
      };
      socket.onclose = async (event) => {
        if (stopped) return;
        setState("offline");
        // 4401: token expired or revoked. Refresh first; if that fails the app signs out.
        if (event.code === 4401 && !(await refreshSession().catch(() => false))) return;
        retry = setTimeout(connect, Math.min(30_000, 1000 * 2 ** attempt++));
      };
    };
    connect();
    return () => { stopped = true; clearTimeout(retry); socket?.close(); };
  }, [enabled, queries]);

  return state;
}
