"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ActionForm, errorMessage } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Card, Field, Notice, Select } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatDate } from "@/lib/utils";
import type { Invitation, Member, Page, Role } from "@/types/api";

const ROLES: Role[] = ["owner", "admin", "engineer", "analyst", "viewer"];
const BASE = "/organizations/current";
const PAGE = 25;

export default function UsersPage() {
  const { session, can } = useAuth();
  const manage = can("members:manage");
  const queries = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [confirming, setConfirming] = useState<string | null>(null);
  const members = useQuery({ queryKey: ["members", offset], queryFn: () => api<Page<Member>>(`${BASE}/members?limit=${PAGE}&offset=${offset}`) });
  const invitations = useQuery({ queryKey: ["invitations"], queryFn: () => api<Invitation[]>(`${BASE}/invitations`), enabled: manage });
  const refresh = () => queries.invalidateQueries();
  const change = useMutation({ mutationFn: (v: { id: string; role: Role }) => api(`${BASE}/members/${v.id}`, { method: "PATCH", body: { role: v.role } }), onSettled: refresh });
  const remove = useMutation({ mutationFn: (id: string) => api(`${BASE}/members/${id}`, { method: "DELETE" }), onSettled: refresh });
  const revoke = useMutation({ mutationFn: (id: string) => api(`${BASE}/invitations/${id}`, { method: "DELETE" }), onSettled: refresh });
  const failure = members.error ?? invitations.error ?? change.error ?? remove.error ?? revoke.error;

  // An admin cannot grant or manage a role above their own.
  const grantable = session?.organization.role === "owner" ? ROLES : ROLES.filter((r) => r !== "owner");

  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">User Management</h1>
      {failure && <Notice>{errorMessage(failure)}</Notice>}
      <Card title={`Members (${members.data?.total ?? "…"})`}>
        <div className="relative overflow-x-auto">
          <table className="w-full text-left">
            <thead className="text-xs text-muted">
              <tr><th className="py-2 font-medium">Name</th><th className="font-medium">Role</th><th className="font-medium">Joined</th><th><span className="sr-only">Actions</span></th></tr>
            </thead>
            <tbody>
              {members.data?.items.map((m) => {
                const editable = manage && grantable.includes(m.role);
                return (
                  <tr key={m.user_id} className="border-t border-line">
                    <td className="py-2 pr-3"><p>{m.full_name}</p><p className="text-xs text-muted">{m.email}</p></td>
                    <td className="pr-3">
                      {editable ? (
                        <Select aria-label={`Role for ${m.email}`} value={m.role}
                          onChange={(e) => change.mutate({ id: m.user_id, role: e.target.value as Role })}>
                          {grantable.map((r) => <option key={r}>{r}</option>)}
                        </Select>
                      ) : m.role}
                    </td>
                    <td className="pr-3 whitespace-nowrap text-muted">{formatDate(m.joined_at)}</td>
                    <td className="text-right">
                      {editable && m.user_id !== session?.user.id && (
                        <Button variant="danger" size="sm" onClick={() => {
                          if (confirming === m.user_id) { remove.mutate(m.user_id); setConfirming(null); } else setConfirming(m.user_id);
                        }}>
                          {confirming === m.user_id ? "Confirm removal" : "Remove"}
                        </Button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {(members.data?.total ?? 0) > PAGE && (
          <div className="mt-3 flex justify-end gap-2">
            <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset(offset - PAGE)}>Previous</Button>
            <Button variant="outline" size="sm" disabled={offset + PAGE >= (members.data?.total ?? 0)} onClick={() => setOffset(offset + PAGE)}>Next</Button>
          </div>
        )}
      </Card>
      {manage && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card title="Invite a member">
            <ActionForm submitLabel="Send invitation" success="Invitation sent. Locally, mail appears at http://localhost:58025."
              onSubmit={async (v, form) => { await api(`${BASE}/invitations`, { method: "POST", body: v }); form.reset(); await refresh(); }}>
              <Field label="Email" name="email" type="email" required />
              <label className="block text-xs font-medium text-muted">Role
                <Select name="role" defaultValue="viewer" className="mt-1.5 block w-full">{grantable.map((r) => <option key={r}>{r}</option>)}</Select>
              </label>
            </ActionForm>
          </Card>
          <Card title="Pending invitations">
            {invitations.data?.length === 0 && <p className="text-muted">No pending invitations.</p>}
            <ul className="divide-y divide-line">
              {invitations.data?.map((i) => (
                <li key={i.id} className="flex items-center justify-between gap-3 py-2">
                  <div className="min-w-0"><p className="truncate">{i.email}</p><p className="text-xs text-muted">{i.role} · expires {formatDate(i.expires_at)}</p></div>
                  <Button variant="ghost" size="sm" onClick={() => revoke.mutate(i.id)}>Revoke</Button>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      )}
    </div>
  );
}
