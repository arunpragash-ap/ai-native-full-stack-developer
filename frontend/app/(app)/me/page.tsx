"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Transcript } from "@/components/transcript";
import { Badge, Card, Empty, LabelBadge, PageHeader, ScoreBar } from "@/components/ui";
import { api, fmt } from "@/lib/api";
import type { Conversation, Label } from "@/lib/types";

type Mine = Conversation & { reviewed_evaluation_id: string | null };
interface Final {
  conversation: Conversation;
  final: { overall_score: number; passed: boolean; compliance_label: Label; feedback: string | null; decision: string };
  criteria: { criterion_key: string; score: number; explanation: string }[];
}

// Support agents see only their own conversations, and only evaluations a human has reviewed.
export default function MyFeedback() {
  const [open, setOpen] = useState<string | null>(null);
  const list = useQuery({ queryKey: ["me-convs"], queryFn: () => api<{ items: Mine[] }>("/api/me/conversations") });
  const detail = useQuery({ queryKey: ["me-eval", open], queryFn: () => api<Final>(`/api/me/evaluations/${open}`), enabled: !!open });
  return (
    <div>
      <PageHeader title="My feedback" subtitle="Your conversations and the reviewed quality results." />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="My conversations">
          {!list.data?.items.length ? (
            <Empty>No conversations assigned to you.</Empty>
          ) : (
            <ul className="space-y-1">
              {list.data.items.map((c) => (
                <li key={c.id}>
                  <button
                    disabled={!c.reviewed_evaluation_id}
                    onClick={() => setOpen(c.reviewed_evaluation_id)}
                    className="w-full rounded-md px-2 py-1.5 text-left text-sm hover:bg-gray-50 disabled:cursor-default disabled:opacity-60"
                  >
                    <div className="flex justify-between">
                      <span className="font-medium">{c.subject || c.external_id}</span>
                      {c.reviewed_evaluation_id ? <Badge tone="blue">reviewed</Badge> : <Badge>awaiting review</Badge>}
                    </div>
                    <div className="text-xs text-gray-500">{c.channel} · {fmt.date(c.created_at)}</div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>
        {detail.data && (
          <div className="space-y-4 lg:col-span-2">
            <Card title="Result">
              <div className="flex items-center gap-3">
                <span className="tabular text-3xl font-semibold">{detail.data.final.overall_score.toFixed(1)}</span>
                <LabelBadge label={detail.data.final.compliance_label} />
              </div>
              {detail.data.final.feedback && <p className="mt-2 rounded-md bg-sky-50 p-3 text-sm text-sky-900">Reviewer feedback: {detail.data.final.feedback}</p>}
              <ul className="mt-3 divide-y divide-gray-100">
                {detail.data.criteria.map((c) => (
                  <li key={c.criterion_key} className="py-2">
                    <div className="flex justify-between text-sm font-medium">
                      {c.criterion_key.replaceAll("_", " ")} <ScoreBar score={c.score} />
                    </div>
                    <p className="text-xs text-gray-600">{c.explanation}</p>
                  </li>
                ))}
              </ul>
            </Card>
            <Card title="Transcript">
              <Transcript messages={detail.data.conversation.messages ?? []} />
            </Card>
          </div>
        )}
      </div>
    </div>
  );
}
