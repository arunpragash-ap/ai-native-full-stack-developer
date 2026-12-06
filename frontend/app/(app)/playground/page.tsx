"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { Badge, Button, Card, Empty, ErrorBox, LabelBadge, PageHeader, Spinner, td, th, VerdictBadge } from "@/components/ui";
import { api, fmt } from "@/lib/api";
import type { Conversation, Label, ModelConfig } from "@/lib/types";

interface Side {
  job_id: string;
  status: string;
  error: string | null;
  config_id: string;
  config_name: string;
  model: string;
  provider: string;
  model_id: string;
  prompt_version: number;
  temperature: number;
  evaluation: null | {
    id: string;
    overall_score: number;
    passed: boolean;
    compliance_label: Label;
    summary: string | null;
    input_tokens: number;
    output_tokens: number;
    cost_usd: number;
    latency_ms: number;
    used_fallback: boolean;
    criteria: Record<string, number>;
    claims: { text: string; verdict: string }[];
    findings: { policy_ref: string; title: string; severity: string; evidence_status: string }[];
  };
}
interface Run {
  id: string;
  conversation_id: string;
  conversation_subject: string | null;
  complete: boolean;
  labels_agree: boolean;
  sides: Side[];
  criteria: { criterion_key: string; scores: (number | null)[]; spread: number }[];
}

export default function PlaygroundPage() {
  const [conv, setConv] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [runId, setRunId] = useState<string | null>(null);
  const convs = useQuery({ queryKey: ["pg-convs"], queryFn: () => api<{ items: Conversation[] }>("/api/conversations?limit=200") });
  const configs = useQuery({ queryKey: ["configs"], queryFn: () => api<{ items: ModelConfig[] }>("/api/model-configs") });
  const history = useQuery({ queryKey: ["pg-runs"], queryFn: () => api<{ items: { id: string; conversation_subject: string; configs: string[]; created_at: string }[] }>("/api/playground/runs") });
  const run = useQuery({
    queryKey: ["pg-run", runId],
    queryFn: () => api<Run>(`/api/playground/runs/${runId}`),
    enabled: !!runId,
    refetchInterval: (q) => (q.state.data?.complete ? false : 1000),
  });
  const start = useMutation({
    mutationFn: () => api<Run>("/api/playground/runs", { method: "POST", json: { conversation_id: conv, config_ids: picked } }),
    onSuccess: (r) => {
      setRunId(r.id);
      history.refetch();
    },
  });
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : p.length < 4 ? [...p, id] : p));
  const r = run.data;

  return (
    <div>
      <PageHeader title="Model comparison playground" subtitle="Run one conversation through 2–4 configurations. Results never affect production KPIs or the review queue." />
      <div className="mb-4 grid gap-4 lg:grid-cols-3">
        <Card title="1. Conversation">
          <select className="w-full rounded-md border border-gray-300 px-2 py-1.5 text-sm" value={conv} onChange={(e) => setConv(e.target.value)}>
            <option value="">Choose…</option>
            {convs.data?.items.map((c) => (
              <option key={c.id} value={c.id}>
                {c.subject || c.external_id || c.id.slice(0, 8)} ({c.channel})
              </option>
            ))}
          </select>
        </Card>
        <Card title={`2. Configurations (${picked.length}/4)`}>
          <ul className="max-h-40 space-y-1 overflow-auto">
            {configs.data?.items.map((c) => (
              <li key={c.id}>
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={picked.includes(c.id)} onChange={() => toggle(c.id)} />
                  {c.name} <span className="text-xs text-gray-400">{c.model?.display_name}</span>
                  {c.is_production && <Badge tone="blue">production</Badge>}
                </label>
              </li>
            ))}
          </ul>
        </Card>
        <Card title="3. Run">
          <Button disabled={!conv || picked.length < 2 || start.isPending} onClick={() => start.mutate()}>
            Compare
          </Button>
          <ErrorBox error={start.error} />
          {!!history.data?.items.length && (
            <div className="mt-3">
              <div className="text-xs font-semibold uppercase text-gray-500">Recent</div>
              <ul className="mt-1 space-y-0.5">
                {history.data.items.slice(0, 5).map((h) => (
                  <li key={h.id}>
                    <button onClick={() => setRunId(h.id)} className="text-left text-xs text-indigo-700 hover:underline">
                      {h.conversation_subject}: {h.configs.join(" vs ")}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </Card>
      </div>

      {!r ? (
        runId ? <Spinner /> : <Empty>Pick a conversation and at least two configurations.</Empty>
      ) : (
        <Card
          title={
            <span className="flex items-center gap-2">
              <Link className="text-indigo-700 hover:underline" href={`/conversations/${r.conversation_id}`}>
                {r.conversation_subject}
              </Link>
              {r.complete ? r.labels_agree ? <Badge tone="green">labels agree</Badge> : <Badge tone="red">labels disagree</Badge> : <Spinner />}
            </span>
          }
        >
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead className="border-b border-gray-100">
                <tr>
                  <th className={th}></th>
                  {r.sides.map((s) => (
                    <th key={s.job_id} className={th}>
                      <div className="normal-case text-gray-900">{s.config_name}</div>
                      <div className="font-normal normal-case">
                        <code>{s.model_id}</code> · prompt v{s.prompt_version} · t={s.temperature}
                      </div>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-50">
                <Row label="Status" sides={r.sides} render={(s) => (s.status === "succeeded" ? <Badge tone="green">done</Badge> : <span>{s.status} {s.error && <span className="text-xs text-red-700">{s.error}</span>}</span>)} />
                <Row label="Compliance" sides={r.sides} render={(s) => s.evaluation && <LabelBadge label={s.evaluation.compliance_label} />} />
                <Row label="Overall score" sides={r.sides} render={(s) => s.evaluation && <b>{s.evaluation.overall_score.toFixed(1)}</b>} />
                {r.criteria.map((c) => (
                  <tr key={c.criterion_key}>
                    <td className={`${td} text-gray-500`}>
                      {c.criterion_key.replaceAll("_", " ")} {c.spread >= 15 && <Badge tone="amber">Δ{c.spread.toFixed(0)}</Badge>}
                    </td>
                    {c.scores.map((v, i) => (
                      <td key={i} className={`${td} tabular`}>
                        {v ?? "–"}
                      </td>
                    ))}
                  </tr>
                ))}
                <Row label="Findings" sides={r.sides} render={(s) => s.evaluation && (s.evaluation.findings.length ? s.evaluation.findings.map((f) => <div key={f.policy_ref} className="text-xs"><Badge tone={f.severity === "high" ? "red" : "amber"}>{f.severity}</Badge> {f.title}</div>) : <span className="text-xs text-gray-400">none</span>)} />
                <Row label="Claims" sides={r.sides} render={(s) => s.evaluation && s.evaluation.claims.map((c, i) => <div key={i} className="text-xs"><VerdictBadge verdict={c.verdict} /> {c.text}</div>)} />
                <Row label="Latency" sides={r.sides} render={(s) => s.evaluation && `${(s.evaluation.latency_ms / 1000).toFixed(2)}s`} />
                <Row label="Tokens (in/out)" sides={r.sides} render={(s) => s.evaluation && `${s.evaluation.input_tokens} / ${s.evaluation.output_tokens}`} />
                <Row label="Estimated cost" sides={r.sides} render={(s) => s.evaluation && fmt.usd(s.evaluation.cost_usd)} />
                <Row label="Trace" sides={r.sides} render={(s) => <Link className="text-xs text-indigo-600 hover:underline" href={`/executions/${s.job_id}`}>open</Link>} />
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  );
}

function Row({ label, sides, render }: { label: string; sides: Side[]; render: (s: Side) => React.ReactNode }) {
  return (
    <tr>
      <td className={`${td} align-top text-gray-500`}>{label}</td>
      {sides.map((s) => (
        <td key={s.job_id} className={`${td} align-top`}>
          {render(s)}
        </td>
      ))}
    </tr>
  );
}
