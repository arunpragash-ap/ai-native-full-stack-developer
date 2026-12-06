"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { Badge, Card, Empty, LabelBadge, PageHeader, td, th } from "@/components/ui";
import { api, fmt } from "@/lib/api";
import type { Label } from "@/lib/types";

interface Row {
  id: string;
  conversation_subject: string | null;
  channel: string;
  config_name: string;
  overall_score: number;
  compliance_label: Label;
  injection_flag: boolean;
  reviewed: boolean;
  created_at: string;
}

export default function ReviewQueue() {
  const [label, setLabel] = useState("");
  const [reviewed, setReviewed] = useState("false");
  const { data } = useQuery({
    queryKey: ["reviews", label, reviewed],
    queryFn: () => api<{ total: number; items: Row[] }>(`/api/evaluations?limit=100${label ? `&label=${label}` : ""}${reviewed ? `&reviewed=${reviewed}` : ""}`),
  });
  return (
    <div>
      <PageHeader title="Review queue" subtitle="Production evaluations. Violations and needs-review first." />
      <Card>
        <div className="mb-3 flex gap-2">
          <select className="rounded-md border border-gray-300 px-2 py-1 text-sm" value={reviewed} onChange={(e) => setReviewed(e.target.value)}>
            <option value="false">Not reviewed</option>
            <option value="true">Reviewed</option>
            <option value="">All</option>
          </select>
          <select className="rounded-md border border-gray-300 px-2 py-1 text-sm" value={label} onChange={(e) => setLabel(e.target.value)}>
            <option value="">All labels</option>
            <option value="violation">Violation</option>
            <option value="needs_review">Needs review</option>
            <option value="compliant">Compliant</option>
          </select>
        </div>
        {!data?.items.length ? (
          <Empty>Nothing to review.</Empty>
        ) : (
          <table className="w-full">
            <thead className="border-b border-gray-100">
              <tr>
                <th className={th}>Conversation</th>
                <th className={th}>Channel</th>
                <th className={th}>Config</th>
                <th className={th}>Score</th>
                <th className={th}>Label</th>
                <th className={th}>Status</th>
                <th className={th}>Evaluated</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-50">
              {[...data.items]
                .sort((a, b) => rank(a.compliance_label) - rank(b.compliance_label))
                .map((e) => (
                  <tr key={e.id} className="hover:bg-gray-50">
                    <td className={td}>
                      <Link className="font-medium text-indigo-700 hover:underline" href={`/evaluations/${e.id}`}>
                        {e.conversation_subject || e.id.slice(0, 8)}
                      </Link>
                      {e.injection_flag && <span className="ml-2"><Badge tone="amber">injection</Badge></span>}
                    </td>
                    <td className={td}>{e.channel}</td>
                    <td className={td}>{e.config_name}</td>
                    <td className={`${td} tabular`}>{e.overall_score.toFixed(1)}</td>
                    <td className={td}><LabelBadge label={e.compliance_label} /></td>
                    <td className={td}>{e.reviewed ? <Badge tone="blue">reviewed</Badge> : <Badge>pending</Badge>}</td>
                    <td className={`${td} text-gray-500`}>{fmt.date(e.created_at)}</td>
                  </tr>
                ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}

function rank(l: Label) {
  return l === "violation" ? 0 : l === "needs_review" ? 1 : 2;
}
