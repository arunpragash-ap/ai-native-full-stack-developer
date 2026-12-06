"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { PageHeader, Stat } from "@/components/ui";
import { api } from "@/lib/api";

type Count = { total: number };

function useCount(key: string, url: string) {
  return useQuery({ queryKey: ["count", key], queryFn: () => api<Count>(url) });
}

export default function Dashboard() {
  const q = useCount;
  const convs = q("convs", "/api/conversations?limit=1");
  const evals = q("evals", "/api/evaluations?limit=1");
  const pending = q("pending", "/api/evaluations?limit=1&reviewed=false");
  const violations = q("viol", "/api/evaluations?limit=1&label=violation");
  const review = q("nr", "/api/evaluations?limit=1&label=needs_review");
  const reviewed = q("rev", "/api/evaluations?limit=1&reviewed=true");
  const v = (r: { data?: Count }) => r.data?.total ?? "…";
  return (
    <div>
      <PageHeader title="Dashboard" subtitle="Production evaluations only. Playground and regression runs are excluded." />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
        <Stat label="Conversations" value={v(convs)} />
        <Stat label="Evaluations" value={v(evals)} />
        <Stat label="Pending reviews" value={v(pending)} />
        <Stat label="Violations" value={v(violations)} tone="red" />
        <Stat label="Needs review" value={v(review)} />
        <Stat label="Human-reviewed" value={v(reviewed)} />
      </div>
      <p className="mt-6 text-sm text-gray-500">
        Start with <Link className="text-indigo-600 hover:underline" href="/conversations">Conversations</Link> or the{" "}
        <Link className="text-indigo-600 hover:underline" href="/regression">regression gate</Link>.
      </p>
    </div>
  );
}
