"use client";

import { LoginForm } from "@/components/admin/login-form";
import { useAdminToken } from "@/lib/admin";

/** The admin login in front of every mapper page. */
export function MapperGate({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useAdminToken();
  if (token) return children;
  return (
    <main className="px-4 py-16">
      <LoginForm onToken={setToken} />
    </main>
  );
}
