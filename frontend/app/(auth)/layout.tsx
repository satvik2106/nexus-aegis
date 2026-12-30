"use client";

import { ShieldCheck } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";
import { useAuth } from "@/lib/auth";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  const { session } = useAuth();
  const router = useRouter();
  const path = usePathname();
  // Invitations and resets must work even when someone is already signed in.
  const redirect = session && (path === "/login" || path === "/register");
  useEffect(() => { if (redirect) router.replace("/"); }, [redirect, router]);

  return (
    <main className="grid min-h-screen place-items-center px-4 py-10">
      <div className="w-full max-w-sm">
        <div className="mb-6 flex flex-col items-center text-center">
          <ShieldCheck className="mb-3 size-10 text-accent" aria-hidden />
          <p className="text-xl font-semibold tracking-[0.25em]">NEXUS AEGIS</p>
          <p className="mt-1 text-xs text-muted">Predict. Investigate. Defend. Recover. Evolve.</p>
        </div>
        <div className="rounded-2xl border border-line bg-surface/80 p-6 shadow-2xl shadow-black/40 backdrop-blur">{children}</div>
      </div>
    </main>
  );
}
