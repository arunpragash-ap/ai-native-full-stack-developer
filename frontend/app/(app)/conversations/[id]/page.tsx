"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { use, useState } from "react";
import { Transcript } from "@/components/transcript";
import { Badge, Button, Card, ErrorBox, LabelBadge, PageHeader, Spinner } from "@/components/ui";
import { api, fmt } from "@/lib/api";
import type { Conversation, Job, ModelConfig } from "@/lib/types";
import { can, useMe } from "../../../providers";

export default function ConversationDetail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const me = useMe();
  const qc = useQueryClient();
  const [configId, setConfigId] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  const conv = useQuery({ queryKey: ["conversation", id], queryFn: () => api<Conversation>(`/api/conversations/${id}`) });
  const configs = useQuery({
    queryKey: ["configs"],
    queryFn: () => api<{ items: ModelConfig[] }>("/api/model-configs"),
    enabled: can(me, "evaluation:run"),
  });
  const job = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => api<Job>(`/api/jobs/${jobId}`),
    enabled: !!jobId,
    refetchInterval: (q) => (q.state.data && ["succeeded", "failed", "cancelled"].includes(q.state.data.status) ? false : 1000),
  });
  if (job.data?.status === "succeeded" && conv.data && !conv.data.evaluations?.some((e) => e.id === job.data?.evaluation_id)) {
    qc.invalidateQueries({ queryKey: ["conversation", id] });
  }
  const evaluate = useMutation({
    mutationFn: () =>
      api<Job>("/api/evaluations", {
        method: "POST",
        json: { conversation_id: id, config_id: configId || undefined },
        headers: { "Idempotency-Key": crypto.randomUUID() },
      }),
    onSuccess: (j) => setJobId(j.id),
  });
  const cancel = useMutation({ mutationFn: () => api(`/api/jobs/${jobId}/cancel`, { method: "POST" }), onSuccess: () => job.refetch() });

  if (!conv.data) return <Spinner />;
  const c = conv.data;
  return (
    <div>
      <PageHeader
        title={c.subject || c.external_id || "Conversation"}
        subtitle={
          <span className="flex items-center gap-2">
            <Badge tone="blue">{c.channel}</Badge> Agent: {c.agent_name ?? "unassigned"} · {c.message_count} messages · source {c.source_format}
          </span>
        }
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Transcript" className="lg:col-span-2">
          <Transcript messages={c.messages ?? []} />
        </Card>
        <div className="space-y-4">
          {can(me, "evaluation:run") && (
            <Card title="Run AI evaluation">
              <select className="mb-2 w-full rounded-md border border-gray-300 px-2 py-1.5 text-sm" value={configId} onChange={(e) => setConfigId(e.target.value)}>
                <option value="">Production configuration</option>
                {configs.data?.items.map((cfg) => (
                  <option key={cfg.id} value={cfg.id}>
                    {cfg.name}
                    {cfg.is_production ? " (production)" : ""}
                  </option>
                ))}
              </select>
              <Button onClick={() => evaluate.mutate()} disabled={evaluate.isPending}>
                Evaluate
              </Button>
              <ErrorBox error={evaluate.error} />
              {job.data && (
                <div className="mt-3 rounded-md bg-gray-50 p-3 text-sm">
                  <div className="flex items-center justify-between">
                    <span>
                      Job <code className="text-xs">{job.data.id.slice(0, 8)}</code>: <b>{job.data.status}</b> (attempt {job.data.attempts}/{job.data.max_attempts})
                    </span>
                    {["pending", "queued", "running"].includes(job.data.status) && (
                      <Button variant="ghost" onClick={() => cancel.mutate()}>
                        Cancel
                      </Button>
                    )}
                  </div>
                  {job.data.last_error && <div className="mt-1 text-xs text-red-700">{job.data.last_error}</div>}
                  {job.data.evaluation_id && (
                    <Link className="mt-1 inline-block text-indigo-600 hover:underline" href={`/evaluations/${job.data.evaluation_id}`}>
                      Open evaluation →
                    </Link>
                  )}
                </div>
              )}
            </Card>
          )}
          <Card title="Evaluations">
            {!c.evaluations?.length ? (
              <div className="text-sm text-gray-500">Not evaluated yet.</div>
            ) : (
              <ul className="space-y-2">
                {c.evaluations.map((e) => (
                  <li key={e.id} className="flex items-center justify-between text-sm">
                    <Link className="text-indigo-700 hover:underline" href={`/evaluations/${e.id}`}>
                      {e.config_name}
                    </Link>
                    <span className="flex items-center gap-2">
                      {e.purpose !== "production" && <Badge tone="violet">{e.purpose}</Badge>}
                      <span className="tabular">{e.overall_score.toFixed(1)}</span>
                      <LabelBadge label={e.compliance_label} />
                    </span>
                  </li>
                ))}
              </ul>
            )}
            <div className="mt-2 text-xs text-gray-400">Started {fmt.date(c.started_at)}</div>
          </Card>
        </div>
      </div>
    </div>
  );
}
