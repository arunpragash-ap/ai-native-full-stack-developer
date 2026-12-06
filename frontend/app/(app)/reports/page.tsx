"use client";

import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { emptyFilters, Filters, toQuery } from "@/components/filters";
import { Badge, Card, Empty, PageHeader, td, th } from "@/components/ui";
import { api, fmt } from "@/lib/api";

const TABS = [
  ["quality-trends", "Quality trends"],
  ["complaints", "Recurring complaints"],
  ["compliance-issues", "Compliance issues"],
  ["review-disagreement", "Review disagreement"],
  ["ai-costs", "AI costs"],
  ["model-performance", "Model performance"],
] as const;
type Tab = (typeof TABS)[number][0];

/* eslint-disable @typescript-eslint/no-explicit-any */
function Table({ rows, cols }: { rows: any[]; cols: [string, string, ((v: any, r: any) => React.ReactNode)?][] }) {
  if (!rows.length) return <Empty>No data for these filters.</Empty>;
  return (
    <table className="w-full">
      <thead className="border-b border-gray-100">
        <tr>
          {cols.map(([, label]) => (
            <th key={label} className={th}>
              {label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody className="divide-y divide-gray-50">
        {rows.map((r, i) => (
          <tr key={i}>
            {cols.map(([k, label, render]) => (
              <td key={label} className={`${td} tabular`}>
                {render ? render(r[k], r) : (r[k] ?? "–")}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Report({ tab, q, bucket }: { tab: Tab; q: string; bucket: string }) {
  const url = `/api/reports/${tab}${q}${tab === "quality-trends" ? `${q ? "&" : "?"}bucket=${bucket}` : ""}`;
  const { data } = useQuery({ queryKey: ["report", url], queryFn: () => api<any>(url) });
  if (!data) return <Empty>Loading…</Empty>;
  const pct = (v: number | null) => fmt.pct(v);
  switch (tab) {
    case "quality-trends":
      return (
        <>
          {data.items.length > 0 && (
            <div className="mb-4 h-60">
              <ResponsiveContainer>
                <LineChart data={data.items}>
                  <CartesianGrid stroke="#f1f5f9" />
                  <XAxis dataKey="period" fontSize={12} />
                  <YAxis domain={[0, 100]} fontSize={12} />
                  <Tooltip />
                  <Legend />
                  <Line dataKey="avg_score" name="Avg score" stroke="#4f46e5" strokeWidth={2} />
                  <Line dataKey={(r: any) => (r.pass_rate ?? 0) * 100} name="Pass rate %" stroke="#059669" strokeWidth={2} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
          <Table rows={data.items} cols={[["period", "Period"], ["evaluations", "Evaluations"], ["avg_score", "Avg score"], ["pass_rate", "Pass rate", pct], ["violations", "Violations"]]} />
        </>
      );
    case "complaints":
      return (
        <>
          <div className="mb-4 h-56">
            <ResponsiveContainer>
              <BarChart data={data.items}>
                <CartesianGrid stroke="#f1f5f9" />
                <XAxis dataKey="category" fontSize={12} />
                <YAxis allowDecimals={false} fontSize={12} />
                <Tooltip />
                <Bar dataKey="count" fill="#4f46e5" />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <Table rows={data.items} cols={[["category", "Category", (v) => v.replaceAll("_", " ")], ["count", "Conversations"], ["share", "Share", pct]]} />
        </>
      );
    case "compliance-issues":
      return (
        <div className="space-y-4">
          <div>
            <h3 className="mb-1 text-sm font-semibold">Policy findings (latest evaluation per conversation)</h3>
            <Table
              rows={data.findings}
              cols={[
                ["policy_ref", "Policy"],
                ["title", "Finding"],
                ["severity", "Severity", (v) => <Badge tone={v === "high" ? "red" : v === "medium" ? "amber" : "gray"}>{v}</Badge>],
                ["count", "Findings"],
                ["conversations", "Conversations"],
                ["supported", "With evidence"],
              ]}
            />
          </div>
          <div>
            <h3 className="mb-1 text-sm font-semibold">Failure rate per criterion</h3>
            <Table rows={data.criteria} cols={[["criterion_key", "Criterion"], ["evaluated", "Evaluated"], ["failure_rate", "Failure rate", pct], ["avg_score", "Avg score"]]} />
          </div>
        </div>
      );
    case "review-disagreement":
      return (
        <div className="space-y-4">
          <Table
            rows={data.criteria}
            cols={[["criterion_key", "Criterion"], ["reviewed", "Reviewed"], ["overridden", "Overridden"], ["override_rate", "Override rate", pct], ["mean_abs_diff", "Mean |AI − human|"]]}
          />
          <Table rows={data.items} cols={[["item_type", "Item type"], ["decided", "Decided"], ["rejected", "Rejected"], ["rejection_rate", "Rejection rate", pct]]} />
          <div>
            <h3 className="mb-1 text-sm font-semibold">Label: AI vs human</h3>
            <Table rows={data.label_matrix} cols={[["ai_label", "AI label"], ["human_label", "Human label"], ["count", "Count"]]} />
          </div>
        </div>
      );
    case "ai-costs":
      return (
        <>
          <div className="mb-3 flex gap-6 text-sm">
            <span>
              Total <b>{fmt.usd(data.total_cost_usd)}</b>
            </span>
            <span>
              Evaluations <b>{data.evaluations}</b>
            </span>
            <span>
              Per evaluation <b>{fmt.usd(data.cost_per_evaluation_usd)}</b>
            </span>
          </div>
          <Table rows={data.by_day} cols={[["day", "Day"], ["config_name", "Config"], ["model_id", "Model"], ["calls", "LLM calls"], ["tokens", "Tokens"], ["cost_usd", "Cost", (v) => fmt.usd(v)]]} />
        </>
      );
    case "model-performance":
      return (
        <Table
          rows={data.items}
          cols={[
            ["config_name", "Config"],
            ["model_id", "Model", (v) => <code className="text-xs">{v}</code>],
            ["jobs_finished", "Jobs"],
            ["failure_rate", "Failure rate", pct],
            ["latency_p50_ms", "p50 ms"],
            ["latency_p95_ms", "p95 ms"],
            ["cost_per_eval_usd", "Cost / eval", (v) => fmt.usd(v)],
            ["human_agreement", "Human agreement", (v, r) => (r.reviewed ? `${pct(v)} (${r.reviewed})` : "–")],
            [
              "latest_regression",
              "Latest regression",
              (v) =>
                v ? (
                  <span>
                    <Badge tone={v.gate_passed ? "green" : "red"}>{v.gate_passed ? "passed" : "failed"}</Badge> recall {pct(v.violation_recall)}
                    {v.is_simulated && " (sim.)"}
                  </span>
                ) : (
                  "–"
                ),
            ],
          ]}
        />
      );
  }
}

export default function ReportsPage() {
  const [tab, setTab] = useState<Tab>("quality-trends");
  const [f, setF] = useState(emptyFilters);
  const [bucket, setBucket] = useState("day");
  return (
    <div>
      <PageHeader title="Reports" subtitle="Production evaluations only. Filters apply to every report." />
      <div className="mb-3 flex flex-wrap gap-1 border-b border-gray-200">
        {TABS.map(([k, label]) => (
          <button key={k} onClick={() => setTab(k)} className={clsx("-mb-px border-b-2 px-3 py-2 text-sm", tab === k ? "border-indigo-600 font-medium text-indigo-700" : "border-transparent text-gray-600 hover:text-gray-900")}>
            {label}
          </button>
        ))}
      </div>
      <Filters value={f} onChange={setF} criterion={tab === "compliance-issues" || tab === "review-disagreement"} />
      <Card
        actions={
          tab === "quality-trends" && (
            <select className="rounded-md border border-gray-300 px-2 py-1 text-sm" value={bucket} onChange={(e) => setBucket(e.target.value)}>
              <option value="day">Daily</option>
              <option value="week">Weekly</option>
            </select>
          )
        }
        title={TABS.find((t) => t[0] === tab)?.[1]}
      >
        <Report tab={tab} q={toQuery(f)} bucket={bucket} />
      </Card>
    </div>
  );
}
