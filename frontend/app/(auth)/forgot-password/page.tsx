"use client";

import Link from "next/link";
import { ActionForm } from "@/components/form";
import { Field } from "@/components/ui/primitives";
import { api } from "@/lib/api";

export default function ForgotPasswordPage() {
  return (
    <>
      <h1 className="mb-4 text-base font-semibold">Reset your password</h1>
      <ActionForm
        submitLabel="Send reset link"
        success="If an account exists for that email, a reset link has been sent. Locally, mail appears at http://localhost:58025."
        onSubmit={(v) => api("/auth/forgot-password", { method: "POST", body: v })}
      >
        <Field label="Email" name="email" type="email" autoComplete="email" required />
      </ActionForm>
      <p className="mt-4 text-center text-xs"><Link href="/login" className="text-accent">Back to sign in</Link></p>
    </>
  );
}
