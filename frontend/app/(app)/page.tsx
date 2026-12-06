"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { emptyFilters, Filters, toQuery } from "@/components/filters";
import { Badge, Card, Empty, PageHeader, Stat } from "@/components/ui";
import { api, fmt } from "@/lib/api";

interface Dashboard {
  total_conversations: number;
  evaluated_conversations: number;
  pending_reviews: number;
  average_quality_score: number | null;
  potential_violations: { violation: number; needs_review: number; total: number };
  human_reviewed: number;
  ai_accuracy: {
    reviewed: number;
    label_agreement: number | null;
    score_mae: number | null;
    finding_approval_rate: number | null;
    production_config_regression: { label_accuracy: number | null; violation_recall: number | null; is_simulated: boolean } | null;
  };
  tokens: { input: number; output: number; total: number };
  estimated_cost_usd: number;
  avg_latency_ms: { job: number | null; llm: number | null };
}

interface Trend {
  period: string;
  evaluations: number;
  avg_score: number | null;
  pass_rate: number | null;
  violations: number;
}

export default function DashboardPage() {
  const [f, setF] = useState(emptyFilters);
  const q = toQuery(f);
  const { data: d } = useQuery({ queryKey: ["dashboard", q], queryFn: () => api<Dashboard>(`/api/dashboard${q}`) });
  const trends = useQuery({ queryKey: ["trends", q], queryFn: () => api<{ items: Trend[] }>(`/api/reports/quality-trends${q}`) });
  const v = (x: number | null | undefined, digits = 0) => (x === null || x === undefined ? "–" : x.toLocaleString(undefined, { maximumFractionDigits: digits }));
  const acc = d?.ai_accuracy;
  const reg = acc?.production_config_regression;
  return (
    <div>
      <PageHeader title="Dashboard" subtitle="Production evaluations only, latest per conversation. Playground and regression runs are excluded." />
      <Filters value={f} onChange={setF} />
      {!d ? (
        <Empty>Loading…</Empty>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
            <Stat label="Total conversations" value={v(d.total_conversations)} />
            <Stat label="Evaluated conversations" value={v(d.evaluated_conversations)} />
            <Stat label="Pending reviews" value={<Link href="/reviews" className="hover:underline">{v(d.pending_reviews)}</Link>} hint="flagged or sampled, not yet reviewed" />
            <Stat label="Average quality score" value={v(d.average_quality_score, 1)} />
            <Stat
              label="Potential violations"
              value={v(d.potential_violations.total)}
              tone={d.potential_violations.violation ? "red" : undefined}
              hint={`${d.potential_violations.violation} violation · ${d.potential_violations.needs_review} needs review`}
            />
            <Stat label="Human-reviewed" value={v(d.human_reviewed)} />
            <Stat
              label="AI accuracy (vs humans)"
              value={fmt.pct(acc?.label_agreement)}
              hint={
                <>
                  label agreement on {acc?.reviewed ?? 0} reviews · score MAE {fmt.num(acc?.score_mae)} · findings approved {fmt.pct(acc?.finding_approval_rate)}
                  {reg && (
                    <div>
                      regression: accuracy {fmt.pct(reg.label_accuracy)}, violation recall {fmt.pct(reg.violation_recall)}
                      {reg.is_simulated && " (simulated)"}
                    </div>
                  )}
                </>
              }
            />
            <Stat label="Token consumption" value={v(d.tokens.total)} hint={`${v(d.tokens.input)} in · ${v(d.tokens.output)} out`} />
            <Stat label="Estimated AI cost" value={fmt.usd(d.estimated_cost_usd)} />
            <Stat
              label="Avg evaluation latency"
              value={d.avg_latency_ms.job === null ? "–" : `${(d.avg_latency_ms.job / 1000).toFixed(1)}s`}
              hint={d.avg_latency_ms.llm === null ? undefined : `LLM time ${(d.avg_latency_ms.llm / 1000).toFixed(1)}s`}
            />
          </div>
          <Card title="Quality trend" className="mt-4" actions={<Link href="/reports" className="text-sm text-indigo-600 hover:underline">All reports →</Link>}>
            {!trends.data?.items.length ? (
              <Empty>No evaluations in this period.</Empty>
            ) : (
              <div className="h-64">
                <ResponsiveContainer>
                  <LineChart data={trends.data.items} margin={{ left: -10, right: 10 }}>
                    <CartesianGrid stroke="#f1f5f9" />
                    <XAxis dataKey="period" fontSize={12} />
                    <YAxis yAxisId="s" domain={[0, 100]} fontSize={12} />
                    <YAxis yAxisId="n" orientation="right" fontSize={12} allowDecimals={false} />
                    <Tooltip />
                    <Line yAxisId="s" dataKey="avg_score" name="Avg score" stroke="#4f46e5" strokeWidth={2} dot={{ r: 3 }} />
                    <Line yAxisId="n" dataKey="violations" name="Violations" stroke="#dc2626" strokeWidth={2} dot={{ r: 3 }} />
                    <Line yAxisId="n" dataKey="evaluations" name="Evaluations" stroke="#94a3b8" dot={{ r: 3 }} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}
            {reg?.is_simulated && (
              <div className="mt-2">
                <Badge tone="violet">Regression figures come from simulated (mock) runs</Badge>
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
