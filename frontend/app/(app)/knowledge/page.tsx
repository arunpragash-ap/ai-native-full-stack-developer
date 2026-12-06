"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Badge, Button, Card, Empty, ErrorBox, PageHeader, td, th } from "@/components/ui";
import { api, fmt } from "@/lib/api";
import { can, useMe } from "../../providers";

interface Doc {
  id: string;
  title: string;
  category: string;
  status: string;
  created_at: string;
  chunk_count: number;
}
interface Hit {
  chunk_id: string;
  document_id: string;
  title: string;
  heading: string | null;
  text: string;
  score: number;
  keyword_match: boolean;
}

const input = "rounded-md border border-gray-300 px-2 py-1.5 text-sm";

export default function KnowledgePage() {
  const me = useMe();
  const qc = useQueryClient();
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState("policy");
  const [file, setFile] = useState<File | null>(null);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const docs = useQuery({ queryKey: ["kb"], queryFn: () => api<{ items: Doc[] }>("/api/kb/documents") });
  const doc = useQuery({
    queryKey: ["kb-doc", open],
    queryFn: () => api<Doc & { chunks: { id: string; seq: number; heading: string | null; text: string }[] }>(`/api/kb/documents/${open}`),
    enabled: !!open,
  });
  const search = useMutation({ mutationFn: () => api<{ items: Hit[] }>(`/api/kb/search?q=${encodeURIComponent(q)}&k=5`) });
  const upload = useMutation({
    mutationFn: () => {
      const fd = new FormData();
      fd.append("file", file!);
      fd.append("title", title);
      fd.append("category", category);
      return api("/api/kb/documents", { method: "POST", body: fd });
    },
    onSuccess: () => {
      setTitle("");
      setFile(null);
      qc.invalidateQueries({ queryKey: ["kb"] });
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => api(`/api/kb/documents/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["kb"] }),
  });
  const download = async (id: string) => {
    const r = await api<{ url: string }>(`/api/kb/documents/${id}/download`);
    window.open(r.url, "_blank", "noopener");
  };
  const active = docs.data?.items.filter((d) => d.status !== "deleted") ?? [];

  return (
    <div>
      <PageHeader title="Knowledge base" subtitle="Company policies and procedures the AI must cite as evidence. Chunked, embedded and searchable (vector + full text)." />
      <div className="mb-4 grid gap-4 lg:grid-cols-2">
        {can(me, "kb:write") && (
          <Card title="Upload document (.txt, .md, .pdf)">
            <div className="flex flex-wrap gap-2">
              <input className={`${input} flex-1`} placeholder="Title" value={title} onChange={(e) => setTitle(e.target.value)} />
              <select className={input} value={category} onChange={(e) => setCategory(e.target.value)}>
                {["policy", "procedure", "faq", "product", "compliance"].map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
              <input type="file" accept=".txt,.md,.pdf" className="text-sm" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
              <Button disabled={!file || !title || upload.isPending} onClick={() => upload.mutate()}>
                {upload.isPending ? "Embedding…" : "Upload"}
              </Button>
            </div>
            <ErrorBox error={upload.error} />
          </Card>
        )}
        <Card title="Retrieval tester">
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (q) search.mutate();
            }}
          >
            <input className={`${input} flex-1`} placeholder="e.g. refund after 45 days" value={q} onChange={(e) => setQ(e.target.value)} />
            <Button type="submit" variant="secondary">
              Search
            </Button>
          </form>
          <ul className="mt-2 space-y-2">
            {search.data?.items.map((h) => (
              <li key={h.chunk_id} className="rounded border-l-2 border-indigo-300 bg-gray-50 px-2 py-1 text-xs">
                <div className="flex justify-between">
                  <b>
                    {h.title}
                    {h.heading ? ` › ${h.heading}` : ""}
                  </b>
                  <span className="tabular text-gray-500">
                    sim {h.score.toFixed(2)} {h.keyword_match && <Badge tone="blue">keyword</Badge>}
                  </span>
                </div>
                <div className="line-clamp-3 text-gray-700">{h.text}</div>
              </li>
            ))}
            {search.data && !search.data.items.length && <li className="text-sm text-gray-500">No matching policy.</li>}
          </ul>
        </Card>
      </div>
      <div className="grid gap-4 lg:grid-cols-5">
        <Card title={`Documents (${active.length})`} className="lg:col-span-3">
          {!active.length ? (
            <Empty>No documents.</Empty>
          ) : (
            <table className="w-full">
              <thead className="border-b border-gray-100">
                <tr>
                  {["Title", "Category", "Chunks", "Status", "Added", ""].map((h) => (
                    <th key={h} className={th}>
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-50">
                {active.map((d) => (
                  <tr key={d.id} className={open === d.id ? "bg-indigo-50/50" : ""}>
                    <td className={td}>
                      <button className="font-medium text-indigo-700 hover:underline" onClick={() => setOpen(d.id)}>
                        {d.title}
                      </button>
                    </td>
                    <td className={td}>{d.category}</td>
                    <td className={td}>{d.chunk_count}</td>
                    <td className={td}>
                      <Badge tone={d.status === "ready" ? "green" : "amber"}>{d.status}</Badge>
                    </td>
                    <td className={`${td} text-gray-500`}>{fmt.date(d.created_at)}</td>
                    <td className={`${td} whitespace-nowrap text-right`}>
                      <button className="text-xs text-indigo-600 hover:underline" onClick={() => download(d.id)}>
                        download
                      </button>
                      {can(me, "kb:write") && (
                        <button className="ml-3 text-xs text-red-600 hover:underline" onClick={() => remove.mutate(d.id)}>
                          delete
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        <Card title={doc.data ? `${doc.data.title}: ${doc.data.chunk_count} chunks` : "Chunks"} className="lg:col-span-2">
          {!doc.data ? (
            <Empty>Select a document to see how it was chunked.</Empty>
          ) : (
            <ol className="max-h-[32rem] space-y-2 overflow-auto">
              {doc.data.chunks.map((c) => (
                <li key={c.id} className="rounded bg-gray-50 p-2 text-xs">
                  <div className="font-medium text-gray-700">
                    #{c.seq} {c.heading}
                  </div>
                  <div className="whitespace-pre-wrap text-gray-600">{c.text}</div>
                </li>
              ))}
            </ol>
          )}
        </Card>
      </div>
    </div>
  );
}
