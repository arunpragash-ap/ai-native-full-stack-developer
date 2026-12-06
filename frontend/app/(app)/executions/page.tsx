"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { Badge, Button, Card, Empty, PageHeader, td, th } from "@/components/ui";
import { api, fmt } from "@/lib/api";
import type { Job } from "@/lib/types";
import { can, useMe } from "../../providers";

type Row = Job & { llm_calls: number; input_tokens: number; output_tokens: number; cost_usd: number; llm_latency_ms: number; errors: number };

const STATUS_TONE: Record<string, "green" | "red" | "amber" | "gray"> = { succeeded: "green", failed: "red", running: "amber", cancelled: "gray" };

export default function ExecutionsPage() {
  const me = useMe();
  const [purpose, setPurpose] = useState("");
  const { data, refetch } = useQuery({
    queryKey: ["executions", purpose],
    queryFn: () => api<{ items: Row[] }>(`/api/executions?limit=200${purpose ? `&purpose=${purpose}` : ""}`),
    refetchInterval: 5000,
  });
  const retry = useMutation({ mutationFn: (id: string) => api(`/api/jobs/${id}/retry`, { method: "POST" }), onSuccess: () => refetch() });
  const recover = useMutation({ mutationFn: () => api<{ recovered: number }>("/api/jobs/recover", { method: "POST" }), onSuccess: () => refetch() });
  return (
    <div>
      <PageHeader
        title="AI executions"
        subtitle="Every evaluation job with its LLM calls, tokens, cost and errors. Includes playground and regression jobs."
        actions={
          can(me, "evaluation:run") && (
            <Button variant="secondary" onClick={() => recover.mutate()} disabled={recover.isPending}>
              Recover failed jobs
            </Button>
          )
        }
      />
      {recover.data && <div className="mb-3 text-sm text-emerald-700">Requeued {recover.data.recovered} failed job(s).</div>}
      <Card>
        <div className="mb-3">
          <select className="rounded-md border border-gray-300 px-2 py-1 text-sm" value={purpose} onChange={(e) => setPurpose(e.target.value)}>
            <option value="">All purposes</option>
            <option value="production">Production</option>
            <option value="playground">Playground</option>
            <option value="dataset">Regression (dataset)</option>
            <option value="prompt_test">Prompt test</option>
            <option value="consistency">Consistency</option>
          </select>
        </div>
        {!data?.items.length ? (
          <Empty>No executions.</Empty>
        ) : (
          <table className="w-full">
            <thead className="border-b border-gray-100">
              <tr>
                {["Job", "Purpose", "Config / model", "Status", "Attempts", "LLM calls", "Tokens", "Cost", "LLM time", "Created", ""].map((h) => (
                  <th key={h} className={th}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-50">
              {data.items.map((j) => (
                <tr key={j.id}>
                  <td className={td}>
                    <Link className="font-mono text-xs text-indigo-700 hover:underline" href={`/executions/${j.id}`}>
                      {j.id.slice(0, 8)}
                    </Link>
                  </td>
                  <td className={td}>
                    <Badge tone={j.purpose === "production" ? "blue" : "violet"}>{j.purpose}</Badge>
                  </td>
                  <td className={td}>
                    {j.config_name} <code className="text-xs text-gray-500">{j.model_id}</code>
                  </td>
                  <td className={td}>
                    <Badge tone={STATUS_TONE[j.status] ?? "gray"}>{j.status}</Badge>
                    {j.error_kind && <span className="ml-1 text-xs text-red-700">{j.error_kind}</span>}
                  </td>
                  <td className={`${td} tabular`}>
                    {j.attempts}/{j.max_attempts}
                  </td>
                  <td className={`${td} tabular`}>
                    {j.llm_calls}
                    {j.errors > 0 && <span className="text-red-600"> ({j.errors} err)</span>}
                  </td>
                  <td className={`${td} tabular`}>{j.input_tokens + j.output_tokens}</td>
                  <td className={`${td} tabular`}>{fmt.usd(j.cost_usd)}</td>
                  <td className={`${td} tabular`}>{(j.llm_latency_ms / 1000).toFixed(1)}s</td>
                  <td className={`${td} text-gray-500`}>{fmt.date(j.created_at)}</td>
                  <td className={td}>
                    {can(me, "evaluation:run") && ["failed", "cancelled"].includes(j.status) && (
                      <button className="text-xs text-indigo-600 hover:underline" onClick={() => retry.mutate(j.id)}>
                        retry
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
