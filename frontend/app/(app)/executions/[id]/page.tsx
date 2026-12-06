"use client";

import { useQuery } from "@tanstack/react-query";
import { use } from "react";
import { Badge, Card, PageHeader, Spinner, td, th } from "@/components/ui";
import { api, fmt } from "@/lib/api";
import type { Job } from "@/lib/types";

interface Stage {
  execution_id: string;
  attempt: number;
  stage: string;
  provider: string;
  model_id: string;
  prompt_version: number;
  status: string;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  error: string | null;
  created_at: string;
}
interface Trace {
  job: Job;
  snapshot: { config_name: string; config_hash: string; model: { model_id: string; provider: string }; prompt: { name: string; version: number; hash: string }; criteria_version: number; temperature: number };
  stages: Stage[];
}

export default function ExecutionTrace({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data } = useQuery({ queryKey: ["trace", id], queryFn: () => api<Trace>(`/api/executions/${id}`) });
  if (!data) return <Spinner />;
  const s = data.snapshot;
  const total = data.stages.reduce((a, x) => ({ ms: a.ms + x.latency_ms, tok: a.tok + x.input_tokens + x.output_tokens, usd: a.usd + x.cost_usd }), { ms: 0, tok: 0, usd: 0 });
  return (
    <div>
      <PageHeader
        title="AI execution trace"
        subtitle={`Job ${data.job.id} · ${data.job.purpose} · ${data.job.status} · attempt ${data.job.attempts}/${data.job.max_attempts}`}
      />
      <Card title="Execution snapshot (frozen at enqueue)" className="mb-4">
        <div className="grid grid-cols-2 gap-2 text-sm md:grid-cols-4">
          <div>Config: <b>{s.config_name}</b></div>
          <div>Model: <code>{s.model.provider}/{s.model.model_id}</code></div>
          <div>Prompt: {s.prompt.name} v{s.prompt.version}</div>
          <div>Criteria v{s.criteria_version} · temp {s.temperature}</div>
        </div>
        <div className="mt-1 text-xs text-gray-500">config hash <code>{s.config_hash}</code></div>
        {data.job.last_error && <div className="mt-2 text-sm text-red-700">{data.job.error_kind}: {data.job.last_error}</div>}
      </Card>
      <Card title={`LLM calls (${data.stages.length}) · ${total.tok} tokens · ${fmt.usd(total.usd)} · ${(total.ms / 1000).toFixed(2)}s`}>
        <table className="w-full">
          <thead className="border-b border-gray-100">
            <tr>
              {["Stage", "Attempt", "Model", "Status", "Latency", "Tokens in/out", "Cost", "Error"].map((h) => (
                <th key={h} className={th}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-50">
            {data.stages.map((x) => (
              <tr key={x.execution_id + x.stage + x.attempt}>
                <td className={td}>{x.stage}</td>
                <td className={td}>{x.attempt}</td>
                <td className={td}><code className="text-xs">{x.model_id}</code></td>
                <td className={td}><Badge tone={x.status === "ok" ? "green" : x.status === "repaired" ? "amber" : "red"}>{x.status}</Badge></td>
                <td className={`${td} tabular`}>{x.latency_ms} ms</td>
                <td className={`${td} tabular`}>{x.input_tokens}/{x.output_tokens}</td>
                <td className={`${td} tabular`}>{fmt.usd(x.cost_usd)}</td>
                <td className={`${td} text-xs text-red-700`}>{x.error}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
}
