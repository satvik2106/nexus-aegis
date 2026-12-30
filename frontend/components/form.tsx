"use client";

import { useState } from "react";
import { Button } from "./ui/button";
import { Notice } from "./ui/primitives";
import { ApiError } from "@/lib/api";

export const errorMessage = (error: unknown) =>
  error instanceof ApiError
    ? error.details?.map((d) => `${d.field}: ${d.message.replace("Value error, ", "")}`).join("; ") || error.message
    : "Could not reach the server.";

/** Form with pending, error and success states shared by every submission in the app. */
export function ActionForm({ onSubmit, submitLabel, success, children }: {
  onSubmit: (values: Record<string, string>, form: HTMLFormElement) => Promise<void>;
  submitLabel: string;
  success?: string;
  children: React.ReactNode;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    setPending(true); setError(null); setDone(false);
    try {
      await onSubmit(Object.fromEntries(new FormData(form)) as Record<string, string>, form);
      setDone(true);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3">
      {children}
      {error && <Notice>{error}</Notice>}
      {done && success && <Notice tone="ok">{success}</Notice>}
      <Button type="submit" disabled={pending} className="w-full">{pending ? "Working…" : submitLabel}</Button>
    </form>
  );
}
