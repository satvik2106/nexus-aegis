"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ActionForm, errorMessage } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Badge, Card, Field, Notice } from "@/components/ui/primitives";
import { Loaded, Page, Table, when } from "@/features/intel/common";
import { useSimulation } from "@/features/telemetry/connect";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";

interface Token { id: string; name: string; prefix: string; scopes: string[]; expires_at: string; last_used_at: string | null; revoked_at: string | null }
interface AgentCard { name: string; description: string; skills: { id: string; name: string; description: string }[] }

export default function Route() {
  const { can } = useAuth();
  const queries = useQueryClient();
  const simulation = useSimulation();
  const [secret, setSecret] = useState<string | null>(null);
  const manage = can("tokens:manage");
  const tokens = useQuery({ queryKey: ["tokens"], queryFn: () => api<{ tokens: Token[]; scopes: Record<string, string> }>("/tokens"), enabled: manage });
  const card = useQuery({ queryKey: ["agent-card"], queryFn: async () => (await fetch("/.well-known/agent-card.json")).json() as Promise<AgentCard> });
  const revoke = useMutation({ mutationFn: (id: string) => api(`/tokens/${id}`, { method: "DELETE" }), onSuccess: () => queries.invalidateQueries({ queryKey: ["tokens"] }) });
  const disconnect = useMutation({ mutationFn: () => api("/simulation/connect", { method: "DELETE" }), onSuccess: () => queries.invalidateQueries() });
  const connect = useMutation({ mutationFn: () => api("/simulation/connect", { method: "POST" }), onSuccess: () => queries.invalidateQueries() });
  const [confirming, setConfirming] = useState(false);
  const origin = typeof window === "undefined" ? "" : window.location.origin;

  return (
    <Page title="Integrations" subtitle="What is connected to this workspace and how external tools reach it.">
      <Card title="Local simulated environment" actions={<Badge tone={simulation.data?.connected ? "ok" : "neutral"}>{simulation.data?.connected ? "connected" : "not connected"}</Badge>}>
        <p className="text-xs text-muted">The only telemetry source in this build: eight services running in Docker. No cloud or third-party monitoring connectors are implemented.</p>
        {can("simulation:operate") && (simulation.data?.connected ? (
          confirming ? (
            <div className="mt-3 flex flex-wrap items-center gap-2 text-xs"><span className="text-warn">This deletes this workspace&apos;s simulated services and their telemetry.</span>
              <Button size="sm" variant="danger" onClick={() => { disconnect.mutate(); setConfirming(false); }}>Disconnect</Button><Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>Keep</Button></div>
          ) : <Button className="mt-3" size="sm" variant="outline" onClick={() => setConfirming(true)}>Disconnect…</Button>
        ) : <Button className="mt-3" size="sm" disabled={connect.isPending || simulation.data?.available === false} onClick={() => connect.mutate()}>Connect</Button>)}
        {(connect.error || disconnect.error) && <Notice>{errorMessage(connect.error ?? disconnect.error)}</Notice>}
      </Card>
      <Card title="Model Context Protocol (MCP) server">
        <p className="text-xs">Endpoint <code className="rounded bg-bg px-1">{origin}/mcp</code> (Streamable HTTP). Send an API token as <code>Authorization: Bearer …</code>. Each call is checked against the token scope and your role, and recorded in Agent Observatory.</p>
        {manage ? (
          <div className="mt-3 space-y-3">
            <Loaded query={tokens}>{(t) => (
              <>
                {!!t.tokens.length && <Table head={["Name", "Prefix", "Scopes", "Expires", "Last used", ""]}>
                  {t.tokens.map((k) => <tr key={k.id}><td className="py-1.5 pr-3">{k.name}</td><td className="font-mono">{k.prefix}…</td><td>{k.scopes.join(", ")}</td><td>{when(k.expires_at)}</td><td>{k.last_used_at ? when(k.last_used_at) : "never"}</td>
                    <td>{k.revoked_at ? <Badge tone="bad">revoked</Badge> : <Button size="sm" variant="danger" disabled={revoke.isPending} onClick={() => revoke.mutate(k.id)}>Revoke</Button>}</td></tr>)}
                </Table>}
                <ActionForm submitLabel="Create token" onSubmit={async (v, form) => {
                  const scopes = Object.keys(t.scopes).filter((s) => v[s]);
                  const made = await api<{ token: string }>("/tokens", { method: "POST", body: { name: v.name, scopes, expires_days: Number(v.days) } });
                  setSecret(made.token); form.reset(); await queries.invalidateQueries({ queryKey: ["tokens"] });
                }}>
                  <Field label="Token name" name="name" required minLength={2} />
                  <Field label="Expires after (days)" name="days" type="number" min={1} max={90} defaultValue={30} required />
                  <fieldset className="space-y-1 text-xs"><legend className="text-muted">Scopes</legend>
                    {Object.entries(t.scopes).map(([scope, what]) => <label key={scope} className="flex gap-2"><input type="checkbox" name={scope} defaultChecked={scope === "mcp:read"} /><span><code>{scope}</code> — {what}</span></label>)}
                  </fieldset>
                </ActionForm>
              </>
            )}</Loaded>
            {secret && <Notice tone="accent">Copy this token now; it is not shown again: <code className="break-all">{secret}</code> <button className="ml-2 cursor-pointer underline" onClick={() => setSecret(null)}>Hide</button></Notice>}
            {revoke.error && <Notice>{errorMessage(revoke.error)}</Notice>}
          </div>
        ) : <p className="mt-2 text-xs text-muted">An engineer or above can create API tokens.</p>}
      </Card>
      <Card title="Agent-to-agent (A2A)">
        <p className="mb-2 text-xs text-muted">The agent card is published at <a className="text-accent underline" href="/.well-known/agent-card.json">/.well-known/agent-card.json</a>. The A2A task protocol itself is not implemented; external agents should use MCP.</p>
        <Loaded query={card}>{(c) => <ul className="space-y-1 text-xs">{c.skills.map((s) => <li key={s.id}><span className="font-medium">{s.name}</span> <span className="text-muted">{s.description}</span></li>)}</ul>}</Loaded>
      </Card>
    </Page>
  );
}
