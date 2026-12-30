"use client";

import Link from "next/link";
import { ActionForm } from "@/components/form";
import { Field } from "@/components/ui/primitives";
import { useAuth } from "@/lib/auth";

export default function RegisterPage() {
  const { signIn } = useAuth();
  return (
    <>
      <h1 className="mb-4 text-base font-semibold">Set up your organization</h1>
      <ActionForm submitLabel="Create organization" onSubmit={(v) => signIn("/auth/register", v)}>
        <Field label="Organization name" name="organization_name" required minLength={2} maxLength={120} />
        <Field label="Your name" name="full_name" autoComplete="name" required minLength={2} />
        <Field label="Work email" name="email" type="email" autoComplete="email" required />
        <Field label="Password" name="password" type="password" autoComplete="new-password" required minLength={10}
          hint="At least 10 characters with a letter and a digit." />
      </ActionForm>
      <p className="mt-4 text-center text-xs text-muted">
        Already registered? <Link href="/login" className="text-accent">Sign in</Link>
      </p>
    </>
  );
}
