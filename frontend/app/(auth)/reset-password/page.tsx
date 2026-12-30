"use client";

import Link from "next/link";
import { useState } from "react";
import { ActionForm } from "@/components/form";
import { Field, Notice } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useHashToken } from "@/lib/hash-token";

export default function ResetPasswordPage() {
  const token = useHashToken();
  const [done, setDone] = useState(false);
  return (
    <>
      <h1 className="mb-4 text-base font-semibold">Choose a new password</h1>
      {done ? (
        <Notice tone="ok">Password updated and all sessions signed out.</Notice>
      ) : !token ? (
        <Notice>This link has no reset token. Request a new one.</Notice>
      ) : (
        <ActionForm submitLabel="Update password" onSubmit={async (v) => {
          await api("/auth/reset-password", { method: "POST", body: { token, password: v.password } });
          setDone(true);
        }}>
          <Field label="New password" name="password" type="password" autoComplete="new-password" required minLength={10}
            hint="At least 10 characters with a letter and a digit." />
        </ActionForm>
      )}
      <p className="mt-4 text-center text-xs"><Link href="/login" className="text-accent">Go to sign in</Link></p>
    </>
  );
}
