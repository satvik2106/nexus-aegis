"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ActionForm } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Card, Field } from "@/components/ui/primitives";
import { acceptSession, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatDate } from "@/lib/utils";
import type { AuditEntry, Page } from "@/types/api";

const PAGE = 15;

function AuditLog() {
  const [offset, setOffset] = useState(0);
  const log = useQuery({ queryKey: ["audit", offset], queryFn: () => api<Page<AuditEntry>>(`/organizations/current/audit-logs?limit=${PAGE}&offset=${offset}`) });
  return (
    <Card title={`Audit log (${log.data?.total ?? "…"})`}>
      <div className="relative overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="text-muted"><tr><th className="py-2 font-medium">When</th><th className="font-medium">Action</th><th className="font-medium">Actor</th><th className="font-medium">Address</th></tr></thead>
          <tbody>
            {log.data?.items.map((e) => (
              <tr key={e.id} className="border-t border-line">
                <td className="py-1.5 pr-3 whitespace-nowrap text-muted">{formatDate(e.created_at)}</td>
                <td className="pr-3 font-mono">{e.action}</td>
                <td className="pr-3">{e.actor_email ?? "system"}</td>
                <td className="text-muted">{e.ip_address ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="mt-3 flex justify-end gap-2">
        <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset(offset - PAGE)}>Newer</Button>
        <Button variant="outline" size="sm" disabled={offset + PAGE >= (log.data?.total ?? 0)} onClick={() => setOffset(offset + PAGE)}>Older</Button>
      </div>
    </Card>
  );
}

export default function SettingsPage() {
  const { session, can, reload } = useAuth();
  if (!session) return null;
  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">Settings</h1>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Card title="Your profile">
          <ActionForm submitLabel="Save profile" success="Profile saved." onSubmit={async (v) => { await api("/auth/me", { method: "PATCH", body: v }); await reload(); }}>
            <Field label="Name" name="full_name" defaultValue={session.user.full_name} required minLength={2} />
            <Field label="Email" value={session.user.email} disabled />
          </ActionForm>
        </Card>
        <Card title="Change password">
          <ActionForm submitLabel="Change password and sign out" onSubmit={async (v) => { await api("/auth/change-password", { method: "POST", body: v }); acceptSession(null); }}>
            <Field label="Current password" name="current_password" type="password" autoComplete="current-password" required />
            <Field label="New password" name="new_password" type="password" autoComplete="new-password" required minLength={10} />
          </ActionForm>
        </Card>
        <Card title="Organization">
          {can("org:update") ? (
            <ActionForm key={session.organization.id} submitLabel="Save organization" success="Organization saved."
              onSubmit={async (v) => { await api("/organizations/current", { method: "PATCH", body: v }); await reload(); }}>
              <Field label="Name" name="name" defaultValue={session.organization.name} required minLength={2} />
              <Field label="Identifier" value={session.organization.slug} disabled />
            </ActionForm>
          ) : (
            <p className="text-muted">{session.organization.name} — only admins can change organization settings.</p>
          )}
        </Card>
      </div>
      {can("audit:read") && <AuditLog />}
    </div>
  );
}
