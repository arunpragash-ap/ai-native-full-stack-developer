"use client";

import clsx from "clsx";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { api } from "@/lib/api";
import { can, MeProvider, useMe } from "../providers";

const NAV: { href: string; label: string; perm: string }[] = [
  { href: "/", label: "Dashboard", perm: "analytics:read" },
  { href: "/conversations", label: "Conversations", perm: "conversation:read" },
  { href: "/reviews", label: "Review queue", perm: "review:write" },
  { href: "/reports", label: "Reports", perm: "analytics:read" },
  { href: "/playground", label: "Model playground", perm: "playground:run" },
  { href: "/datasets", label: "Reference datasets", perm: "evaluation:read" },
  { href: "/regression", label: "Regression & gate", perm: "regression:run" },
  { href: "/executions", label: "AI executions", perm: "evaluation:read" },
  { href: "/knowledge", label: "Knowledge base", perm: "kb:read" },
  { href: "/settings", label: "Configuration", perm: "config:read" },
  { href: "/me", label: "My feedback", perm: "self:read" },
];

function Shell({ children }: { children: ReactNode }) {
  const me = useMe();
  const path = usePathname();
  const logout = async () => {
    await api("/api/auth/logout", { method: "POST" });
    window.location.href = "/login";
  };
  return (
    <div className="flex min-h-screen">
      <aside className="w-56 shrink-0 border-r border-gray-200 bg-white">
        <div className="border-b border-gray-100 px-4 py-4">
          <div className="text-sm font-semibold text-indigo-700">QA Compliance</div>
          <div className="mt-0.5 truncate text-xs text-gray-500">{me.org?.name ?? "Platform"}</div>
        </div>
        <nav className="p-2">
          {NAV.filter((n) => can(me, n.perm)).map((n) => {
            const active = n.href === "/" ? path === "/" : path.startsWith(n.href);
            return (
              <Link
                key={n.href}
                href={n.href}
                className={clsx("block rounded-md px-3 py-1.5 text-sm", active ? "bg-indigo-50 font-medium text-indigo-700" : "text-gray-700 hover:bg-gray-50")}
              >
                {n.label}
              </Link>
            );
          })}
        </nav>
        <div className="mt-auto border-t border-gray-100 p-4 text-xs text-gray-500">
          <div className="truncate font-medium text-gray-700">{me.name}</div>
          <div className="truncate">{me.role.replace("_", " ")}</div>
          <button onClick={logout} className="mt-2 text-indigo-600 hover:underline">
            Sign out
          </button>
        </div>
      </aside>
      <main className="min-w-0 flex-1 p-6">{children}</main>
    </div>
  );
}

export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <MeProvider>
      <Shell>{children}</Shell>
    </MeProvider>
  );
}
