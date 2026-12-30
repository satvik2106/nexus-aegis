"use client";

import Link from "next/link";
import { ActionForm } from "@/components/form";
import { Field } from "@/components/ui/primitives";
import { useAuth } from "@/lib/auth";

export default function LoginPage() {
  const { signIn } = useAuth();
  return (
    <>
      <h1 className="mb-4 text-base font-semibold">Sign in</h1>
      <ActionForm submitLabel="Sign in" onSubmit={(v) => signIn("/auth/login", v)}>
        <Field label="Email" name="email" type="email" autoComplete="email" required />
        <Field label="Password" name="password" type="password" autoComplete="current-password" required />
      </ActionForm>
      <div className="mt-4 flex justify-between text-xs text-muted">
        <Link href="/forgot-password" className="hover:text-fg">Forgot password?</Link>
        <Link href="/register" className="hover:text-fg">Create an organization</Link>
      </div>
    </>
  );
}
