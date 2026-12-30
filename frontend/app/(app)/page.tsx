"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { NAV } from "@/components/shell";

export default function HomePage() {
  const router = useRouter();
  useEffect(() => { router.replace(NAV[0].href); }, [router]);
  return null;
}
