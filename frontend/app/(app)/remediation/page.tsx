"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { errorMessage } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Badge, Card, Notice } from "@/components/ui/primitives";
import { ApprovalCard } from "@/features/intel/approval";
import { Loaded, Page, State, Table, useParam, when } from "@/features/intel/common";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";
import type { Approval, Execution, Plan, PlanSummary, TestRun } from "@/types/intel";

function Diff({ text }: { text: string }) {
  return (
    <pre className="overflow-x-auto rounded-lg border border-line bg-bg p-3 text-[11px]">
      {text.split("\n").map((line, n) => (
        <span key={n} className={cn("block", line.startsWith("+") && !line.startsWith("+++") && "bg-ok/10 text-ok",
          line.startsWith("-") && !line.startsWith("---") && "bg-bad/10 text-bad", line.startsWith("@@") && "text-accent")}>{line || " "}</span>
      ))}
    </pre>
  );
}

function Tests({ title, run }: { title: string; run: TestRun }) {
  const tests = run.tests;
  return (
    <div className="min-w-0 rounded-lg border border-line p-3">
      <p className="mb-2 text-xs font-semibold">{title} {tests && <Badge tone={tests.failed ? "bad" : "ok"}>{tests.passed}/{tests.total} passed</Badge>}</p>
      {!tests && <p className="text-xs text-muted">Not run.</p>}
      <ul className="space-y-1 text-[11px]">
        {tests?.cases.map((c, n) => <li key={c.name + n} className={c.passed ? "text-muted" : "text-bad"}>{c.passed ? "✓" : "✕"} {c.name}{c.message && <span className="block pl-4">{c.message}</span>}</li>)}
      </ul>
    </div>
  );
}

function Detail({ id }: { id: string }) {
  const { can } = useAuth();
  const queries = useQueryClient();
  const plan = useQuery({ queryKey: ["plan", id], queryFn: () => api<Plan>(`/remediation/plans/${id}`), refetchInterval: 5000 });
  const approvals = useQuery({ queryKey: ["approvals"], queryFn: () => api<Approval[]>("/approvals"), refetchInterval: 5000 });
  const act = useMutation({
    mutationFn: (step: "request-approval" | "rollback") => api(`/remediation/plans/${id}/${step}`, { method: "POST" }),
    onSuccess: () => queries.invalidateQueries(),
  });
  const approval = approvals.data?.find((a) => a.id === plan.data?.approval_id);
  return (
    <Loaded query={plan}>{(p) => (
      <Card title={p.title} actions={<State value={p.status} />}>
        <div className="space-y-4">
          {p.error && <Notice>{p.error}</Notice>}
          {p.rationale && <p>{p.rationale} <span className="text-xs text-muted">(proposed by {p.generator})</span></p>}
          {p.diff && <Diff text={p.diff} />}
          <div className="grid gap-3 md:grid-cols-2"><Tests title="Before" run={p.before} /><Tests title="After" run={p.after} /></div>
          <div className="text-xs">
            <p className="font-semibold">Security check</p>
            {p.security.guard?.length ? <p className="text-bad">{p.security.guard.join("; ")}</p>
              : p.security.ran ? <p className="text-muted">Static guard passed; bandit reported {p.security.issues?.length ?? 0} issue(s).</p> : <p className="text-muted">Not run.</p>}
            {p.security.isolation && <p className="text-muted">Sandbox: {Object.entries(p.security.isolation).map(([k, v]) => `${k.replaceAll("_", " ")} ${v}`).join(" · ")}</p>}
          </div>
          <div><p className="mb-1 text-xs font-semibold">Trade-offs</p>
            <Table head={["Option", "For", "Against"]}>{p.tradeoffs.map((t) => <tr key={t.label}><td className="py-1.5 pr-3">{t.label}</td><td className="pr-3">{t.pro}</td><td className="text-muted">{t.con}</td></tr>)}</Table></div>
          <div className="flex flex-wrap gap-2">
            {p.status === "tested" && can("remediation:run") && <Button disabled={act.isPending} onClick={() => act.mutate("request-approval")}>Request approval</Button>}
            {p.status === "deployed" && can("approvals:decide") && <Button variant="danger" disabled={act.isPending} onClick={() => act.mutate("rollback")}>Roll back to {p.release}</Button>}
          </div>
          {approval && <ApprovalCard approval={approval} />}
          {act.error && <Notice>{errorMessage(act.error)}</Notice>}
          {p.deployed_release && <p className="text-xs text-muted">Deployed as release {p.deployed_release}.</p>}
        </div>
      </Card>
    )}</Loaded>
  );
}

function Lab() {
  const { can } = useAuth();
  const queries = useQueryClient();
  const select = useParam("/remediation", "plan");
  const requested = useSearchParams().get("plan");
  const release = useQuery({ queryKey: ["release"], queryFn: () => api<{ version: string; source: string; available: string[] }>("/remediation/release"), refetchInterval: 5000 });
  const plans = useQuery({ queryKey: ["plans"], queryFn: () => api<PlanSummary[]>("/remediation/plans"), refetchInterval: 5000 });
  const history = useQuery({ queryKey: ["executions"], queryFn: () => api<Execution[]>("/remediation/executions"), refetchInterval: 10_000 });
  const create = useMutation({
    mutationFn: () => api<Plan>("/remediation/plans", { method: "POST", body: {} }),
    onSuccess: (p) => { queries.invalidateQueries({ queryKey: ["plans"] }); select(p.id); },
  });
  const selected = requested ?? plans.data?.[0]?.id;
  return (
    <Page title="Remediation Lab" needsSimulator
      subtitle="A defect is reproduced, patched and tested inside a container with no network. Only a vetted build matching the tested code is deployed, after approval."
      actions={can("remediation:run") && <Button disabled={create.isPending} onClick={() => create.mutate()}>{create.isPending ? "Testing in sandbox…" : "Analyse current release"}</Button>}>
      {create.error && <Notice>{errorMessage(create.error)}</Notice>}
      <Card title="payment-service">
        <Loaded query={release}>{(r) => (
          <details><summary className="cursor-pointer text-sm">Running release <span className="font-mono">{r.version}</span> — view pricing.py</summary>
            <pre className="mt-2 overflow-x-auto rounded-lg border border-line bg-bg p-3 text-[11px]">{r.source}</pre></details>
        )}</Loaded>
        <p className="mt-2 text-xs text-muted">Inject “Buggy release” from the Command Center to deploy the release with the deliberate pricing bug.</p>
      </Card>
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <Card title="Plans">
          <Loaded query={plans} empty="No plans yet.">{(rows) => (
            <ul className="divide-y divide-line">{rows.map((p) => (
              <li key={p.id}><button onClick={() => select(p.id)} className={cn("w-full cursor-pointer py-2 text-left hover:text-accent", selected === p.id && "text-accent")}>
                <span className="flex items-center justify-between gap-2"><span className="truncate">{p.title}</span><State value={p.status} /></span>
                <span className="text-xs text-muted">{when(p.created_at)}{p.tests_before && ` · before ${p.tests_before.passed}/${p.tests_before.total}`}{p.tests_after && ` · after ${p.tests_after.passed}/${p.tests_after.total}`}</span>
              </button></li>
            ))}</ul>
          )}</Loaded>
        </Card>
        <div className="min-w-0 xl:col-span-2">{selected ? <Detail key={selected} id={selected} /> : <Card><p className="text-muted">Select or create a plan.</p></Card>}</div>
      </div>
      <Card title="Executed changes">
        <Loaded query={history} empty="Nothing has been executed yet.">{(rows) => (
          <Table head={["When", "Action", "Target", "Result", "Executed by", "Approved by"]}>
            {rows.map((e) => <tr key={e.id}><td className="py-1.5 pr-3 text-muted">{when(e.created_at)}</td><td>{e.action.replaceAll("_", " ")}</td><td>{e.target}</td><td title={e.message}><State value={e.status === "succeeded" ? "completed" : "failed"} /></td><td>{e.actor}</td><td>{e.approved_by ?? "—"}</td></tr>)}
          </Table>
        )}</Loaded>
      </Card>
    </Page>
  );
}

export default function Route() {
  return <Suspense><Lab /></Suspense>;
}
