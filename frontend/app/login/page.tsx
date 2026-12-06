"use client";

import { useState } from "react";
import { Button, ErrorBox } from "@/components/ui";
import { api } from "@/lib/api";
import type { Me } from "@/lib/types";

const DEMO = [
  ["Org admin", "admin@acme.example"],
  ["Quality manager", "qm@acme.example"],
  ["Reviewer", "reviewer@acme.example"],
  ["Support agent", "agent@acme.example"],
];

export default function LoginPage() {
  const [email, setEmail] = useState("qm@acme.example");
  const [password, setPassword] = useState("Passw0rd!");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await api<{ user: Me }>("/api/auth/login", { method: "POST", json: { email, password } });
      const next = new URLSearchParams(window.location.search).get("next");
      window.location.href = next || (res.user.role === "agent" ? "/me" : "/");
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center p-6">
      <div className="w-full max-w-sm">
        <h1 className="mb-1 text-xl font-semibold">QA Compliance Platform</h1>
        <p className="mb-6 text-sm text-gray-500">Sign in to review AI quality evaluations.</p>
        <form onSubmit={submit} className="space-y-3 rounded-lg border border-gray-200 bg-white p-5">
          <label className="block text-sm">
            <span className="text-gray-700">Email</span>
            <input className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2 text-sm" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="username" />
          </label>
          <label className="block text-sm">
            <span className="text-gray-700">Password</span>
            <input type="password" className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2 text-sm" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
          </label>
          <ErrorBox error={error} />
          <Button type="submit" disabled={busy} className="w-full justify-center">
            {busy ? "Signing in…" : "Sign in"}
          </Button>
        </form>
        <div className="mt-4 text-xs text-gray-500">
          Demo logins (password <code>Passw0rd!</code>):
          <div className="mt-1 flex flex-wrap gap-1">
            {DEMO.map(([label, e]) => (
              <button key={e} type="button" onClick={() => setEmail(e)} className="rounded border border-gray-200 bg-white px-2 py-0.5 hover:bg-gray-50">
                {label}
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
