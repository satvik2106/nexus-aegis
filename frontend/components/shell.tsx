"use client";

import { BookOpen, Bot, FlaskConical, Gauge, LogOut, Menu, Network, Plug, Radar, Scale, Settings, ShieldAlert, ShieldCheck, Siren, Swords, Users, Wrench, X, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { Select } from "./ui/primitives";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";

/** A route is listed only once it works. `permission` hides what the API would refuse anyway. */
export const NAV: { href: string; label: string; icon: LucideIcon; permission: string }[] = [
  { href: "/command-center", label: "Command Center", icon: Gauge, permission: "telemetry:read" },
  { href: "/infrastructure", label: "Infrastructure Map", icon: Network, permission: "telemetry:read" },
  { href: "/digital-twin", label: "Digital Twin", icon: FlaskConical, permission: "telemetry:read" },
  { href: "/war-room", label: "AI War Room", icon: Swords, permission: "incidents:read" },
  { href: "/incidents", label: "Incidents", icon: Siren, permission: "incidents:read" },
  { href: "/predictive", label: "Predictive Intelligence", icon: Radar, permission: "telemetry:read" },
  { href: "/security", label: "Cyber Defense", icon: ShieldAlert, permission: "security:read" },
  { href: "/remediation", label: "Remediation Lab", icon: Wrench, permission: "incidents:read" },
  { href: "/knowledge", label: "Knowledge Graph", icon: BookOpen, permission: "knowledge:read" },
  { href: "/agents", label: "Agent Observatory", icon: Bot, permission: "governance:read" },
  { href: "/governance", label: "AI Governance", icon: Scale, permission: "governance:read" },
  { href: "/integrations", label: "Integrations", icon: Plug, permission: "org:read" },
  { href: "/users", label: "User Management", icon: Users, permission: "members:read" },
  { href: "/settings", label: "Settings", icon: Settings, permission: "org:read" },
];

export function Shell({ children }: { children: React.ReactNode }) {
  const { session, can, signIn, signOut } = useAuth();
  const path = usePathname();
  const [open, setOpen] = useState(false);
  if (!session) return null;

  return (
    <div className="md:flex">
      <header className="flex items-center justify-between border-b border-line px-4 py-3 md:hidden">
        <span className="font-semibold tracking-widest">NEXUS AEGIS</span>
        <button aria-label="Toggle navigation" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? <X className="size-5" /> : <Menu className="size-5" />}
        </button>
      </header>
      <aside className={cn("w-full shrink-0 flex-col border-line bg-surface/60 p-3 md:sticky md:top-0 md:flex md:h-screen md:overflow-y-auto md:w-56 md:border-r",
        open ? "flex border-b" : "hidden")}>
        <Link href="/" className="mb-5 hidden items-center gap-2 px-2 py-1 md:flex">
          <ShieldCheck className="size-5 text-accent" aria-hidden />
          <span className="text-sm font-semibold tracking-widest">NEXUS AEGIS</span>
        </Link>
        <nav className="space-y-1">
          {NAV.filter((item) => can(item.permission)).map(({ href, label, icon: Icon }) => (
            <Link key={href} href={href} onClick={() => setOpen(false)} aria-current={path === href ? "page" : undefined}
              className={cn("flex items-center gap-2.5 rounded-lg px-3 py-2 text-muted hover:bg-raised hover:text-fg",
                path === href && "bg-raised text-fg")}>
              <Icon className="size-4" aria-hidden />{label}
            </Link>
          ))}
        </nav>
        <div className="mt-6 space-y-2 border-t border-line pt-3 md:mt-auto">
          {session.organizations.length > 1 ? (
            <Select aria-label="Active organization" className="w-full" value={session.organization.id}
              onChange={(e) => signIn("/auth/switch-organization", { organization_id: e.target.value })}>
              {session.organizations.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
            </Select>
          ) : (
            <p className="truncate px-2 text-xs font-medium">{session.organization.name}</p>
          )}
          <p className="truncate px-2 text-xs text-muted">{session.user.full_name} · {session.organization.role}</p>
          <button onClick={signOut} className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-muted hover:bg-raised hover:text-fg">
            <LogOut className="size-4" aria-hidden />Sign out
          </button>
        </div>
      </aside>
      <main className="min-w-0 flex-1 p-4 md:p-6">{children}</main>
    </div>
  );
}
