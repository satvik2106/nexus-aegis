"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { Area, AreaChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { errorMessage } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Badge, Card, Notice } from "@/components/ui/primitives";
import { Loaded, Meter, Page, Severity, State, Table, Tabs, pct, when } from "@/features/intel/common";
import { fmt } from "@/features/telemetry/format";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Scan, SecurityAlert, SecurityOverview, Vulnerability } from "@/types/intel";

const TABS = ["threats", "vulnerabilities", "attack_surface", "OWASP", "access"] as const;

function Threats() {
  const { can } = useAuth();
  const queries = useQueryClient();
  const overview = useQuery({ queryKey: ["security"], queryFn: () => api<SecurityOverview>("/security/overview"), refetchInterval: 5000 });
  const alerts = useQuery({ queryKey: ["alerts"], queryFn: () => api<SecurityAlert[]>("/security/alerts"), refetchInterval: 5000 });
  const resolve = useMutation({
    mutationFn: (id: string) => api(`/security/alerts/${id}`, { method: "PATCH", body: { status: "resolved" } }),
    onSuccess: () => queries.invalidateQueries(),
  });
  return (
    <div className="space-y-4">
      <Loaded query={overview}>{(o) => (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          <Card title="Security posture">
            <p className="text-4xl font-semibold tabular-nums">{o.posture.score}<span className="ml-2 text-base text-muted">grade {o.posture.grade}</span></p>
            <div className="my-2"><Meter value={o.posture.score / 100} tone={o.posture.score >= 75 ? "ok" : o.posture.score >= 50 ? "warn" : "bad"} label="Posture score" /></div>
            <ul className="space-y-1 text-xs text-muted">{o.posture.deductions.map((d) => <li key={d.category + d.reason}>−{d.points} {d.reason}</li>)}</ul>
            <p className="mt-2 text-[11px] text-muted">{o.posture.method}</p>
          </Card>
          <Card title="Sign-in events (15 min, synthetic)" className="lg:col-span-2">
            <div className="h-52" role="img" aria-label="Failed, successful and blocked sign-ins over time">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={o.series}>
                  <CartesianGrid stroke="#1f2942" vertical={false} />
                  <XAxis dataKey="ts" tickFormatter={fmt.time} stroke="#8d98b5" fontSize={10} minTickGap={40} />
                  <YAxis stroke="#8d98b5" fontSize={10} width={36} allowDecimals={false} />
                  <Tooltip contentStyle={{ background: "#131a2c", border: "1px solid #1f2942", borderRadius: 8, fontSize: 12 }} labelFormatter={(v) => fmt.time(String(v))} />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Area dataKey="failure" name="Failed" stroke="#d97706" fill="#d97706" fillOpacity={0.25} isAnimationActive={false} />
                  <Area dataKey="success" name="Successful" stroke="#338ced" fill="#338ced" fillOpacity={0.2} isAnimationActive={false} />
                  <Area dataKey="blocked" name="Blocked" stroke="#a855f7" fill="#a855f7" fillOpacity={0.2} isAnimationActive={false} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
            <Table head={["Source address", "Events", "Failures", "Accounts tried"]}>
              {o.top_sources.slice(0, 5).map((s) => <tr key={s.source_ip}><td className="py-1 font-mono">{s.source_ip}</td><td>{s.events}</td><td>{s.failures}</td><td>{s.accounts}</td></tr>)}
            </Table>
          </Card>
        </div>
      )}</Loaded>
      <Card title="Alerts">
        <Loaded query={alerts} empty="No alerts. Inject “Suspicious logins” from the Command Center to simulate an attack.">{(rows) => (
          <ul className="divide-y divide-line">
            {rows.map((a) => (
              <li key={a.id} className="space-y-1 py-2">
                <div className="flex flex-wrap items-center gap-2"><Severity value={a.severity} /><State value={a.status} /><span className="font-medium">{a.title}</span>
                  {a.mitre && <Badge>MITRE {a.mitre}</Badge>}<span className="text-xs text-muted">confidence {pct(a.confidence)} · {when(a.last_seen)}</span></div>
                <p className="text-xs text-muted">{a.detail}</p>
                <div className="flex gap-3 text-xs">
                  {a.incident_id && <Link className="text-accent hover:underline" href={`/war-room?incident=${a.incident_id}`}>Investigate</Link>}
                  {a.status === "open" && can("security:manage") && <button className="cursor-pointer text-accent hover:underline" onClick={() => resolve.mutate(a.id)}>Mark resolved</button>}
                </div>
              </li>
            ))}
          </ul>
        )}</Loaded>
        {resolve.error && <Notice>{errorMessage(resolve.error)}</Notice>}
      </Card>
    </div>
  );
}

function Vulnerabilities() {
  const { can } = useAuth();
  const queries = useQueryClient();
  const scans = useQuery({ queryKey: ["scans"], queryFn: () => api<Scan[]>("/security/scans") });
  const vulns = useQuery({ queryKey: ["vulns"], queryFn: () => api<Vulnerability[]>("/security/vulnerabilities") });
  const sbom = useQuery({ queryKey: ["sbom"], queryFn: () => api<{ total: number; components: { name: string; version: string; licenses: string[] }[] }>("/security/sbom?limit=200") });
  const upload = useMutation({
    mutationFn: async (file: File) => {
      let body: unknown;
      try { body = JSON.parse(await file.text()); } catch { throw new Error("not json"); }
      return api("/security/scans", { method: "POST", body });
    },
    onSuccess: () => queries.invalidateQueries(),
  });
  return (
    <div className="space-y-4">
      <Card title="Import a scan report">
        <p className="mb-2 text-xs text-muted">Run <code>scripts/security-scan.sh</code>, then import trivy.json, semgrep.json or sbom.cdx.json from <code>security-reports/</code>.</p>
        {can("security:manage") ? (
          <input type="file" accept=".json,application/json" aria-label="Scan report" disabled={upload.isPending}
            onChange={(e) => { const f = e.target.files?.[0]; if (f) upload.mutate(f); e.target.value = ""; }} />
        ) : <p className="text-xs text-muted">An engineer or above can import reports.</p>}
        {upload.error && <Notice>{errorMessage(upload.error)}</Notice>}
        {upload.isSuccess && <Notice tone="ok">Report imported.</Notice>}
        <ul className="mt-2 space-y-1 text-xs text-muted">{scans.data?.slice(0, 6).map((s) => <li key={s.id}>{s.kind} · {s.target} · {s.summary.findings} findings, {s.summary.components} components · {when(s.created_at)}</li>)}</ul>
      </Card>
      <Card title="Findings from the latest scans">
        <Loaded query={vulns} empty="No findings. Either nothing was imported yet or the latest scans are clean.">{(rows) => (
          <div className="max-h-96 overflow-auto">
            <Table head={["Severity", "Finding", "Package", "Fixed in", "Location"]}>
              {rows.map((v) => <tr key={v.id}><td className="py-1.5 pr-3"><Severity value={v.severity} /></td><td className="pr-3"><span className="text-muted">{v.scanner} · {v.rule_id}</span><br />{v.title}</td><td>{v.package ? `${v.package} ${v.installed_version}` : "—"}</td><td>{v.fixed_version ?? "—"}</td><td className="break-all">{v.location}</td></tr>)}
            </Table>
          </div>
        )}</Loaded>
      </Card>
      <Card title={`Software bill of materials${sbom.data?.total ? ` (${sbom.data.total} components)` : ""}`}>
        <Loaded query={sbom}>{(s) => s.components.length ? (
          <div className="max-h-72 overflow-auto"><Table head={["Component", "Version", "Licenses"]}>
            {s.components.map((c, n) => <tr key={c.name + c.version + n}><td className="py-1 pr-3">{c.name}</td><td>{c.version}</td><td>{c.licenses.join(", ") || "—"}</td></tr>)}
          </Table></div>
        ) : <p className="text-muted">Import an SBOM to list components.</p>}</Loaded>
      </Card>
    </div>
  );
}

interface Surface {
  total: number; unauthenticated: number; unreviewed_public: unknown[];
  endpoints: { method: string; path: string; authenticated: boolean; guard: string | null }[];
  exposure: { component: string; listens: string; note: string }[];
}

function AttackSurface() {
  const surface = useQuery({ queryKey: ["surface"], queryFn: () => api<Surface>("/security/attack-surface") });
  return (
    <Loaded query={surface}>{(s) => (
      <div className="space-y-4">
        <Card title="Exposure">
          <p className="mb-2 text-xs text-muted">{s.total} API routes, {s.unauthenticated} public by design, <span className={s.unreviewed_public.length ? "text-bad" : "text-ok"}>{s.unreviewed_public.length} unreviewed public routes</span>. Read from the running application.</p>
          <Table head={["Component", "Listens on", "Protection"]}>{s.exposure.map((e) => <tr key={e.component}><td className="py-1.5 pr-3">{e.component}</td><td className="pr-3 font-mono">{e.listens}</td><td>{e.note}</td></tr>)}</Table>
        </Card>
        <Card title="Routes">
          <div className="max-h-[28rem] overflow-auto"><Table head={["Method", "Path", "Guard"]}>
            {s.endpoints.map((e) => <tr key={e.method + e.path}><td className="py-1 pr-3 font-mono">{e.method}</td><td className="pr-3 font-mono">{e.path}</td><td>{e.authenticated ? e.guard : <Badge tone="warn">public</Badge>}</td></tr>)}
          </Table></div>
        </Card>
      </div>
    )}</Loaded>
  );
}

function Owasp() {
  const data = useQuery({ queryKey: ["owasp"], queryFn: () => api<{ note: string; assessment: { risk: string; status: string; control: string; evidence: string[]; open_findings: number }[] }>("/security/owasp") });
  return (
    <Card title="OWASP Top 10 self-assessment">
      <Loaded query={data}>{(d) => (
        <>
          <p className="mb-2 text-xs text-muted">{d.note}</p>
          <ul className="divide-y divide-line">{d.assessment.map((a) => (
            <li key={a.risk} className="py-2 text-xs"><p className="flex flex-wrap items-center gap-2 text-sm font-medium">{a.risk}<Badge tone={a.status === "implemented" ? "ok" : "warn"}>{a.status}</Badge>{a.open_findings > 0 && <Badge tone="bad">{a.open_findings} open findings</Badge>}</p>
              <p className="mt-1">{a.control}</p><p className="text-muted">{a.evidence.join(", ")}</p></li>
          ))}</ul>
        </>
      )}</Loaded>
    </Card>
  );
}

function Access() {
  const data = useQuery({ queryKey: ["rbac"], queryFn: () => api<{ permissions: string[]; roles: { name: string; members: number; permissions: string[] }[] }>("/security/rbac") });
  return (
    <Card title="Role permissions">
      <Loaded query={data}>{(d) => (
        <Table head={["Permission", ...d.roles.map((r) => `${r.name} (${r.members})`)]}>
          {d.permissions.map((p) => <tr key={p}><td className="py-1 pr-3 font-mono">{p}</td>{d.roles.map((r) => <td key={r.name}>{r.permissions.includes(p) ? <span className="text-ok" aria-label="granted">✓</span> : <span className="text-muted" aria-label="not granted">—</span>}</td>)}</tr>)}
        </Table>
      )}</Loaded>
    </Card>
  );
}

export default function Route() {
  const [tab, setTab] = useState<(typeof TABS)[number]>("threats");
  return (
    <Page title="Cyber Defense" needsSimulator subtitle="Detections run on synthetic authentication events from the simulator. No real system is probed or attacked.">
      <Tabs tabs={TABS} value={tab} onChange={setTab} />
      {tab === "threats" && <Threats />}
      {tab === "vulnerabilities" && <Vulnerabilities />}
      {tab === "attack_surface" && <AttackSurface />}
      {tab === "OWASP" && <Owasp />}
      {tab === "access" && <Access />}
    </Page>
  );
}
