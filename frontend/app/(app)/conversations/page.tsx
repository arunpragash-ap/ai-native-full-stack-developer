"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRef, useState } from "react";
import { Badge, Button, Card, Empty, ErrorBox, LabelBadge, PageHeader, td, th } from "@/components/ui";
import { api, fmt } from "@/lib/api";
import type { Conversation } from "@/lib/types";
import { can, useMe } from "../../providers";

export default function ConversationsPage() {
  const me = useMe();
  const qc = useQueryClient();
  const [channel, setChannel] = useState("");
  const [search, setSearch] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const { data, isLoading } = useQuery({
    queryKey: ["conversations", channel, search],
    queryFn: () => api<{ total: number; items: Conversation[] }>(`/api/conversations?limit=100&channel=${channel}&q=${encodeURIComponent(search)}`),
    refetchInterval: 4000,
  });
  const upload = useMutation({
    mutationFn: async (file: File) => {
      const fd = new FormData();
      fd.append("file", file);
      return api<{ imported: number; warnings: string[] }>("/api/conversations/import", { method: "POST", body: fd });
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["conversations"] }),
  });

  return (
    <div>
      <PageHeader
        title="Conversations"
        subtitle={`${data?.total ?? "…"} conversations. Import phone transcripts, emails and chats as JSON, CSV or TXT.`}
        actions={
          can(me, "conversation:write") && (
            <>
              <input ref={fileRef} type="file" accept=".json,.csv,.txt" className="hidden" onChange={(e) => e.target.files?.[0] && upload.mutate(e.target.files[0])} />
              <Button onClick={() => fileRef.current?.click()} disabled={upload.isPending}>
                {upload.isPending ? "Importing…" : "Import file"}
              </Button>
            </>
          )
        }
      />
      {upload.data && (
        <div className="mb-3 rounded-md border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800">
          Imported {upload.data.imported} conversation(s).{upload.data.warnings.length > 0 && ` Warnings: ${upload.data.warnings.join("; ")}`}
        </div>
      )}
      <ErrorBox error={upload.error} />
      <Card>
        <div className="mb-3 flex gap-2">
          <select className="rounded-md border border-gray-300 px-2 py-1 text-sm" value={channel} onChange={(e) => setChannel(e.target.value)}>
            <option value="">All channels</option>
            <option value="phone">Phone</option>
            <option value="email">Email</option>
            <option value="chat">Chat</option>
          </select>
          <input placeholder="Search subject or ID" className="w-64 rounded-md border border-gray-300 px-2 py-1 text-sm" value={search} onChange={(e) => setSearch(e.target.value)} />
        </div>
        {isLoading ? (
          <Empty>Loading…</Empty>
        ) : !data?.items.length ? (
          <Empty>No conversations yet.</Empty>
        ) : (
          <table className="w-full">
            <thead className="border-b border-gray-100">
              <tr>
                <th className={th}>Subject</th>
                <th className={th}>Channel</th>
                <th className={th}>Agent</th>
                <th className={th}>Messages</th>
                <th className={th}>Latest score</th>
                <th className={th}>Compliance</th>
                <th className={th}>Imported</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-50">
              {data.items.map((c) => (
                <tr key={c.id} className="hover:bg-gray-50">
                  <td className={td}>
                    <Link className="font-medium text-indigo-700 hover:underline" href={`/conversations/${c.id}`}>
                      {c.subject || c.external_id || c.id.slice(0, 8)}
                    </Link>
                  </td>
                  <td className={td}><Badge tone="blue">{c.channel}</Badge></td>
                  <td className={td}>{c.agent_name ?? "–"}</td>
                  <td className={td}>{c.message_count}</td>
                  <td className={`${td} tabular`}>{c.latest_evaluation ? c.latest_evaluation.overall_score.toFixed(1) : "–"}</td>
                  <td className={td}>{c.latest_evaluation ? <LabelBadge label={c.latest_evaluation.compliance_label} /> : <span className="text-xs text-gray-400">not evaluated</span>}</td>
                  <td className={`${td} text-gray-500`}>{fmt.date(c.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
