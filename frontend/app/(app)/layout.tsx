"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { Shell } from "@/components/shell";
import { Notice } from "@/components/ui/primitives";
import { useAuth } from "@/lib/auth";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  const { session, status } = useAuth();
  const router = useRouter();
  const signedOut = status === "ready" && !session;
  useEffect(() => { if (signedOut) router.replace("/login"); }, [signedOut, router]);

  if (status === "error") return <div className="p-6"><Notice>The API is unreachable. Reload once it is running.</Notice></div>;
  if (!session) return <p className="p-6 text-muted">Loading…</p>;
  return <Shell>{children}</Shell>;
}
