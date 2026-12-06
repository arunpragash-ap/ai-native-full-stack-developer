"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { Badge, Button, Card, Empty, ErrorBox, PageHeader, Spinner, td, th } from "@/components/ui";
import { api, fmt } from "@/lib/api";
import type { ModelConfig, RegressionRun, SideMetrics } from "@/lib/types";
import { can, useMe } from "../../providers";

interface Gate {
  production_config_id: string;
  gate_dataset_revision_id: string | null;
  gate_thresholds: Record<string, number>;
}

const ROWS: { key: keyof SideMetrics; label: string; kind: "pct" | "num" | "usd" | "int"; better: "up" | "down"; gate?: boolean }[] = [
  { key: "violation_recall", label: "Violation recall (gate)", kind: "pct", better: "up", gate: true },
  { key: "missed_violations", label: "Violations marked compliant", kind: "int", better: "down", gate: true },
  { key: "downgraded_violations", label: "Violations downgraded to needs review", kind: "int", better: "down" },
  { key: "violation_precision", label: "Violation precision", kind: "pct", better: "up" },
  { key: "flagged_recall", label: "Flagged recall (triage)", kind: "pct", better: "up" },
  { key: "label_accuracy", label: "Label accuracy", kind: "pct", better: "up", gate: true },
  { key: "score_mae", label: "Score MAE vs expected", kind: "num", better: "down", gate: true },
  { key: "finding_recall", label: "Expected findings found", kind: "pct", better: "up" },
  { key: "false_alarms", label: "False alarms", kind: "int", better: "down" },
  { key: "failed_items", label: "Failed items", kind: "int", better: "down", gate: true },
  { key: "total_cost_usd", label: "Total cost", kind: "usd", better: "down" },
  { key: "cost_per_item_usd", label: "Cost per conversation", kind: "usd", better: "down" },
  { key: "total_tokens", label: "Tokens", kind: "int", better: "down" },
  { key: "latency_ms_mean", label: "Mean latency (ms)", kind: "int", better: "down" },
  { key: "latency_ms_p95", label: "p95 latency (ms)", kind: "int", better: "down" },
];

function show(v: unknown, kind: string) {
  if (v === null || v === undefined) return "–";
  const n = v as number;
  return kind === "pct" ? fmt.pct(n) : kind === "usd" ? fmt.usd(n) : kind === "num" ? fmt.num(n) : String(n);
}

export default function RegressionPage() {
  const me = useMe();
  const qc = useQueryClient();
  const [candidate, setCandidate] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const gate = useQuery({ queryKey: ["gate"], queryFn: () => api<Gate>("/api/settings/gate") });
  const configs = useQuery({ queryKey: ["configs"], queryFn: () => api<{ items: ModelConfig[] }>("/api/model-configs") });
  const runs = useQuery({
    queryKey: ["runs"],
    queryFn: () => api<{ items: RegressionRun[] }>("/api/regression-runs"),
    refetchInterval: (q) => (q.state.data?.items.some((r) => r.status === "running") ? 1500 : false),
  });
  const runId = selected ?? runs.data?.items[0]?.id ?? null;
  const run = useQuery({
    queryKey: ["run", runId, runs.data?.items.find((r) => r.id === runId)?.status],
    queryFn: () => api<RegressionRun>(`/api/regression-runs/${runId}`),
    enabled: !!runId,
  });
  const start = useMutation({
    mutationFn: () =>
      api<RegressionRun>("/api/regression-runs", {
        method: "POST",
        json: { dataset_revision_id: gate.data?.gate_dataset_revision_id, candidate_config_id: candidate },
      }),
    onSuccess: (r) => {
      setSelected(r.id);
      qc.invalidateQueries({ queryKey: ["runs"] });
    },
  });
  const promote = useMutation({
    mutationFn: (configId: string) => api(`/api/model-configs/${configId}/promote`, { method: "POST" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["gate"] });
      qc.invalidateQueries({ queryKey: ["configs"] });
    },
  });

  const prod = configs.data?.items.find((c) => c.id === gate.data?.production_config_id);
  const r = run.data;
  return (
    <div>
      <PageHeader
        title="Regression & promotion gate"
        subtitle="A candidate configuration is promoted to production only if its latest run on the gate dataset passes, against the current production baseline."
      />
      <div className="mb-4 grid gap-4 md:grid-cols-3">
        <Card title="Production configuration">
          {prod ? (
            <div>
              <div className="font-medium">{prod.name}</div>
              <div className="text-xs text-gray-500">
                {prod.model?.display_name} · prompt v{prod.prompt?.version} · criteria v{prod.criteria_version} · hash <code>{prod.config_hash.slice(0, 10)}</code>
              </div>
            </div>
          ) : (
            <Spinner />
          )}
        </Card>
        <Card title="Gate thresholds">
          <ul className="text-xs text-gray-700">
            {gate.data &&
              Object.entries(gate.data.gate_thresholds).map(([k, v]) => (
                <li key={k} className="flex justify-between">
                  <span>{k.replaceAll("_", " ")}</span>
                  <span className="tabular font-medium">{v}</span>
                </li>
              ))}
          </ul>
        </Card>
        {can(me, "regression:run") && (
          <Card title="Run regression">
            <select className="mb-2 w-full rounded-md border border-gray-300 px-2 py-1.5 text-sm" value={candidate} onChange={(e) => setCandidate(e.target.value)}>
              <option value="">Choose candidate configuration…</option>
              {configs.data?.items
                .filter((c) => !c.is_production)
                .map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.model?.display_name})
                  </option>
                ))}
            </select>
            <Button disabled={!candidate || !gate.data?.gate_dataset_revision_id || start.isPending} onClick={() => start.mutate()}>
              Run against gate dataset
            </Button>
            {!gate.data?.gate_dataset_revision_id && <div className="mt-1 text-xs text-amber-700">No gate dataset is set.</div>}
            <ErrorBox error={start.error} />
          </Card>
        )}
      </div>

      <div className="grid gap-4 lg:grid-cols-4">
        <Card title="Runs" className="h-fit">
          {!runs.data?.items.length ? (
            <Empty>No runs yet.</Empty>
          ) : (
            <ul className="space-y-1">
              {runs.data.items.map((x) => (
                <li key={x.id}>
                  <button onClick={() => setSelected(x.id)} className={`w-full rounded-md px-2 py-1.5 text-left text-sm ${x.id === runId ? "bg-indigo-50" : "hover:bg-gray-50"}`}>
                    <div className="flex items-center justify-between">
                      <span className="truncate font-medium">{x.candidate_name}</span>
                      {x.status === "running" ? <Badge>running</Badge> : x.gate_passed ? <Badge tone="green">passed</Badge> : <Badge tone="red">failed</Badge>}
                    </div>
                    <div className="text-xs text-gray-500">
                      vs {x.baseline_name} · {fmt.date(x.created_at)}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <div className="space-y-4 lg:col-span-3">
          {r && (
            <>
              <Card
                title={
                  <span className="flex items-center gap-2">
                    {r.candidate_name} <span className="font-normal text-gray-400">vs baseline</span> {r.baseline_name}
                    {r.is_simulated && <Badge tone="violet">SIMULATED (mock models)</Badge>}
                  </span>
                }
                actions={
                  can(me, "config:promote") &&
                  r.status === "completed" && (
                    <Button variant={r.gate_passed ? "primary" : "secondary"} onClick={() => promote.mutate(r.candidate_config_id)} disabled={promote.isPending}>
                      Promote {r.candidate_name}
                    </Button>
                  )
                }
              >
                {r.status === "running" ? (
                  <div className="flex items-center gap-2 text-sm text-gray-600">
                    <Spinner /> Evaluating both configurations on the frozen dataset…
                  </div>
                ) : (
                  <div className={`rounded-md p-3 text-sm ${r.gate_passed ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-800"}`}>
                    <div className="font-semibold">{r.gate_passed ? "Gate passed: candidate can be promoted." : "Gate failed: promotion is blocked."}</div>
                    {r.gate_reasons.length > 0 && (
                      <ul className="mt-1 list-disc pl-5">
                        {r.gate_reasons.map((x) => (
                          <li key={x}>{x}</li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}
                {promote.isSuccess && <div className="mt-2 rounded-md bg-emerald-50 p-2 text-sm text-emerald-800">Promoted. Production configuration updated.</div>}
                {promote.error && (
                  <div className="mt-2">
                    <ErrorBox error={promote.error} />
                    <div className="mt-1 text-xs text-gray-600">Production stays on {prod?.name}.</div>
                  </div>
                )}
              </Card>

              {r.metrics.candidate && r.metrics.baseline && (
                <Card title="Metrics">
                  <table className="w-full">
                    <thead className="border-b border-gray-100">
                      <tr>
                        <th className={th}>Metric</th>
                        <th className={`${th} text-right`}>Baseline</th>
                        <th className={`${th} text-right`}>Candidate</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-50">
                      {ROWS.map((row) => {
                        const b = r.metrics.baseline![row.key] as number | null;
                        const c = r.metrics.candidate![row.key] as number | null;
                        const worse = b !== null && c !== null && (row.better === "up" ? c < b : c > b);
                        return (
                          <tr key={row.key}>
                            <td className={td}>
                              {row.label} {row.gate && <span className="text-xs text-gray-400">gate</span>}
                            </td>
                            <td className={`${td} tabular text-right`}>{show(b, row.kind)}</td>
                            <td className={`${td} tabular text-right font-medium ${worse ? (row.gate ? "text-red-600" : "text-amber-700") : ""}`}>{show(c, row.kind)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </Card>
              )}

              {r.item_results.candidate && (
                <Card title="Where the candidate went wrong">
                  {(["missed_violations", "downgraded_violations", "false_alarms", "failed_items"] as const).map((k) => {
                    const items = r.item_results.candidate?.[k] ?? [];
                    if (!items.length) return null;
                    return (
                      <div key={k} className="mb-3">
                        <div className="mb-1 text-xs font-semibold uppercase text-gray-500">
                          {k.replaceAll("_", " ")} ({items.length})
                        </div>
                        <ul className="space-y-1">
                          {items.map((i) => (
                            <li key={i.item_id} className="flex items-center gap-2 text-sm">
                              <Link className="text-indigo-700 hover:underline" href={i.evaluation_id ? `/evaluations/${i.evaluation_id}` : `/conversations/${i.conversation_id}`}>
                                {r.subjects?.[i.conversation_id] ?? i.conversation_id.slice(0, 8)}
                              </Link>
                              <span className="text-xs text-gray-500">
                                expected {i.expected}
                                {i.predicted ? `, got ${i.predicted}` : ""}
                              </span>
                            </li>
                          ))}
                        </ul>
                      </div>
                    );
                  })}
                </Card>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
