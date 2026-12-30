"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FlaskConical } from "lucide-react";
import { errorMessage } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Card, Notice } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { SimulationState } from "@/types/api";

export function useSimulation() {
  return useQuery({ queryKey: ["simulation"], queryFn: () => api<SimulationState>("/simulation") });
}

/** Shown until the organization connects the local simulator, the only data source in this build. */
export function ConnectSimulator() {
  const { can } = useAuth();
  const queries = useQueryClient();
  const state = useSimulation();
  const connect = useMutation({ mutationFn: () => api("/simulation/connect", { method: "POST" }), onSuccess: () => queries.invalidateQueries() });
  return (
    <Card className="mx-auto max-w-xl text-center">
      <FlaskConical className="mx-auto mb-3 size-8 text-accent" aria-hidden />
      <h2 className="text-base font-semibold">Connect the local simulated environment</h2>
      <p className="mt-2 text-muted">
        Eight simulated services run in Docker and do real work against their own database and queue.
        Everything they report is labelled as simulated. Injecting faults changes their actual behaviour.
      </p>
      {state.data && !state.data.available && <div className="mt-4"><Notice>Another organization on this installation is using the simulator.</Notice></div>}
      {connect.error && <div className="mt-4"><Notice>{errorMessage(connect.error)}</Notice></div>}
      {can("simulation:operate") ? (
        <Button className="mt-4" disabled={connect.isPending || state.data?.available === false} onClick={() => connect.mutate()}>
          {connect.isPending ? "Connecting…" : "Connect simulator"}
        </Button>
      ) : (
        <p className="mt-4 text-xs text-muted">Ask an engineer or admin to connect it.</p>
      )}
    </Card>
  );
}
