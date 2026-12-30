"use client";

import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { ActionForm, errorMessage } from "@/components/form";
import { Field, Notice } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useHashToken } from "@/lib/hash-token";

interface Preview { organization_name: string; email: string; role: string; account_exists: boolean }

export default function AcceptInvitePage() {
  const token = useHashToken();
  const { signIn } = useAuth();
  const router = useRouter();
  const preview = useQuery({
    queryKey: ["invitation", token],
    queryFn: () => api<Preview>("/auth/invitations/lookup", { method: "POST", body: { token } }),
    enabled: !!token,
    retry: false,
  });

  if (!token) return <Notice>This link has no invitation token.</Notice>;
  if (preview.isError) return <Notice>{errorMessage(preview.error)}</Notice>;
  if (!preview.data) return <p className="text-muted">Checking invitation…</p>;
  const { organization_name, email, role, account_exists } = preview.data;

  return (
    <>
      <h1 className="text-base font-semibold">Join {organization_name}</h1>
      <p className="mt-1 mb-4 text-xs text-muted">{email} · {role}</p>
      <ActionForm submitLabel="Accept invitation" onSubmit={async (v) => {
        await signIn("/auth/invitations/accept", { token, ...v });
        router.replace("/");
      }}>
        {!account_exists && <Field label="Your name" name="full_name" autoComplete="name" required minLength={2} />}
        <Field label={account_exists ? "Your existing password" : "Choose a password"} name="password" type="password"
          autoComplete={account_exists ? "current-password" : "new-password"} required />
      </ActionForm>
    </>
  );
}
