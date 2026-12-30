"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { State, label, when } from "./common";
import { errorMessage } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Badge, Notice } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Approval } from "@/types/intel";

/** The human gate. The API enforces who may decide; this only hides what it would refuse. */
export function ApprovalCard({ approval }: { approval: Approval }) {
  const { can, session } = useAuth();
  const queries = useQueryClient();
  const [reason, setReason] = useState("");
  const decide = useMutation({
    mutationFn: (approved: boolean) => api(`/approvals/${approval.id}/decision`, { method: "POST", body: { approved, reason } }),
    onSuccess: () => queries.invalidateQueries(),
  });
  const own = approval.requested_by === session?.user.email;
  return (
    <div className="space-y-2 rounded-lg border border-accent/40 bg-raised/60 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <State value={approval.status} /><Badge tone={approval.risk === "low" ? "neutral" : "warn"}>{approval.risk} risk</Badge>
        <span className="font-medium">{approval.subject.description ?? label(approval.action)}</span>
      </div>
      {!!approval.subject.tradeoffs?.length && <ul className="list-inside list-disc text-xs text-muted">{approval.subject.tradeoffs.map((t) => <li key={t}>{t}</li>)}</ul>}
      {!!approval.policy.checks?.length && <p className="text-xs text-muted">Policy ({approval.policy.engine ?? "python"}): {approval.policy.checks.join(" · ")}</p>}
      <p className="text-xs text-muted">Requested by {approval.requested_by} · {when(approval.created_at)}
        {approval.decided_by && ` · decided by ${approval.decided_by}`}{approval.reason && ` — “${approval.reason}”`}</p>
      {approval.status === "pending" && (can("approvals:decide") && !own ? (
        <div className="space-y-2">
          <input aria-label="Decision reason" placeholder="Reason (optional)" value={reason} onChange={(e) => setReason(e.target.value)}
            className="h-9 w-full rounded-lg border border-line bg-bg/60 px-3" />
          <div className="flex gap-2">
            <Button disabled={decide.isPending} onClick={() => decide.mutate(true)}>Approve and execute</Button>
            <Button variant="danger" disabled={decide.isPending} onClick={() => decide.mutate(false)}>Reject</Button>
          </div>
        </div>
      ) : <p className="text-xs text-warn">{own ? "Someone other than the requester must decide." : "An admin or owner must decide this."}</p>)}
      {decide.error && <Notice>{errorMessage(decide.error)}</Notice>}
    </div>
  );
}
