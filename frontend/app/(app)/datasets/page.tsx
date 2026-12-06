"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Badge, Button, Card, Empty, ErrorBox, LabelBadge, PageHeader, td, th } from "@/components/ui";
import { api, fmt } from "@/lib/api";
import type { Conversation, Label } from "@/lib/types";
import { can, useMe } from "../../providers";

interface Revision {
  id: string;
  revision: number;
  item_count: number;
  violation_count: number;
  compliant_count: number;
  created_at: string;
}
interface DatasetRow {
  id: string;
  name: string;
  description: string | null;
  draft_items: number;
  revisions: Revision[];
}
interface Item {
  id: string;
  conversation_id: string;
  subject: string | null;
  expected_label: Label;
  expected_score: number;
  expected_findings: string[];
  human_label: Label | null;
}

const input = "rounded-md border border-gray-300 px-2 py-1.5 text-sm";

export default function DatasetsPage() {
  const me = useMe();
  const qc = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);
  const [view, setView] = useState<string>("draft"); // "draft" or a revision id
  const [name, setName] = useState("");
  const [item, setItem] = useState({ conversation_id: "", expected_label: "violation", expected_score: 60, expected_findings: "" });
  const datasets = useQuery({ queryKey: ["datasets"], queryFn: () => api<{ items: DatasetRow[] }>("/api/datasets") });
  const gate = useQuery({ queryKey: ["gate"], queryFn: () => api<{ gate_dataset_revision_id: string | null }>("/api/settings/gate") });
  const convs = useQuery({ queryKey: ["pg-convs"], queryFn: () => api<{ items: Conversation[] }>("/api/conversations?limit=200") });
  const dsId = selected ?? datasets.data?.items[0]?.id ?? null;
  const ds = datasets.data?.items.find((d) => d.id === dsId);
  const items = useQuery({
    queryKey: ["ds-items", dsId, view],
    queryFn: () => api<{ items: Item[] }>(`/api/datasets/${dsId}/items${view === "draft" ? "" : `?revision_id=${view}`}`),
    enabled: !!dsId,
  });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["datasets"] });
    qc.invalidateQueries({ queryKey: ["ds-items"] });
    qc.invalidateQueries({ queryKey: ["gate"] });
  };
  const create = useMutation({
    mutationFn: () => api<{ id: string }>("/api/datasets", { method: "POST", json: { name } }),
    onSuccess: (d) => {
      setName("");
      setSelected(d.id);
      setView("draft");
      refresh();
    },
  });
  const add = useMutation({
    mutationFn: () =>
      api(`/api/datasets/${dsId}/items`, {
        method: "POST",
        json: {
          conversation_id: item.conversation_id,
          expected_label: item.expected_label,
          expected_score: Number(item.expected_score),
          expected_findings: item.expected_findings.split(",").map((s) => s.trim()).filter(Boolean),
        },
      }),
    onSuccess: refresh,
  });
  const removeItem = useMutation({ mutationFn: (id: string) => api(`/api/datasets/${dsId}/items/${id}`, { method: "DELETE" }), onSuccess: refresh });
  const freeze = useMutation({
    mutationFn: () => api<Revision>(`/api/datasets/${dsId}/freeze`, { method: "POST" }),
    onSuccess: (r) => {
      setView(r.id);
      refresh();
    },
  });
  const setGate = useMutation({ mutationFn: (rev: string) => api("/api/settings/gate", { method: "PUT", json: { gate_dataset_revision_id: rev } }), onSuccess: refresh });
  const writable = can(me, "dataset:write");

  return (
    <div>
      <PageHeader title="Reference datasets" subtitle="Labelled conversations with expected outcomes. Freezing creates an immutable revision that regression runs use." />
      <div className="grid gap-4 lg:grid-cols-4">
        <div className="space-y-4">
          <Card title="Datasets">
            <ul className="space-y-1">
              {datasets.data?.items.map((d) => (
                <li key={d.id}>
                  <button
                    onClick={() => {
                      setSelected(d.id);
                      setView("draft");
                    }}
                    className={`w-full rounded-md px-2 py-1.5 text-left text-sm ${d.id === dsId ? "bg-indigo-50" : "hover:bg-gray-50"}`}
                  >
                    <div className="font-medium">{d.name}</div>
                    <div className="text-xs text-gray-500">
                      {d.revisions.length} revision(s) · {d.draft_items} draft item(s)
                    </div>
                  </button>
                </li>
              ))}
            </ul>
            {writable && (
              <div className="mt-3 flex gap-2">
                <input className={`${input} flex-1`} placeholder="New dataset name" value={name} onChange={(e) => setName(e.target.value)} />
                <Button disabled={!name} onClick={() => create.mutate()}>
                  Add
                </Button>
              </div>
            )}
          </Card>
          {ds && (
            <Card title="Revisions">
              <button className={`mb-1 w-full rounded-md px-2 py-1 text-left text-sm ${view === "draft" ? "bg-indigo-50" : "hover:bg-gray-50"}`} onClick={() => setView("draft")}>
                Draft ({ds.draft_items} items)
              </button>
              {ds.revisions.map((r) => (
                <div key={r.id} className={`rounded-md px-2 py-1 text-sm ${view === r.id ? "bg-indigo-50" : "hover:bg-gray-50"}`}>
                  <button className="w-full text-left" onClick={() => setView(r.id)}>
                    <span className="font-medium">r{r.revision}</span> · {r.item_count} items ({r.violation_count} violation, {r.compliant_count} compliant)
                    {gate.data?.gate_dataset_revision_id === r.id && (
                      <span className="ml-1">
                        <Badge tone="green">gate</Badge>
                      </span>
                    )}
                  </button>
                  <div className="text-xs text-gray-500">{fmt.date(r.created_at)}</div>
                  {can(me, "config:write") && gate.data?.gate_dataset_revision_id !== r.id && (
                    <button className="text-xs text-indigo-600 hover:underline" onClick={() => setGate.mutate(r.id)}>
                      use as gate dataset
                    </button>
                  )}
                </div>
              ))}
              <ErrorBox error={setGate.error} />
            </Card>
          )}
        </div>

        <div className="space-y-4 lg:col-span-3">
          {ds && view === "draft" && writable && (
            <Card
              title="Add item to draft"
              actions={
                <Button variant="secondary" disabled={!ds.draft_items || freeze.isPending} onClick={() => freeze.mutate()}>
                  Freeze as revision {ds.revisions.length + 1}
                </Button>
              }
            >
              <div className="flex flex-wrap gap-2">
                <select className={`${input} min-w-64 flex-1`} value={item.conversation_id} onChange={(e) => setItem({ ...item, conversation_id: e.target.value })}>
                  <option value="">Conversation…</option>
                  {convs.data?.items.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.subject || c.external_id || c.id.slice(0, 8)}
                    </option>
                  ))}
                </select>
                <select className={input} value={item.expected_label} onChange={(e) => setItem({ ...item, expected_label: e.target.value })}>
                  <option value="violation">violation</option>
                  <option value="needs_review">needs review</option>
                  <option value="compliant">compliant</option>
                </select>
                <input type="number" min={0} max={100} className={`${input} w-20`} value={item.expected_score} onChange={(e) => setItem({ ...item, expected_score: Number(e.target.value) })} />
                <input className={`${input} w-56`} placeholder="expected findings (policy refs, comma separated)" value={item.expected_findings} onChange={(e) => setItem({ ...item, expected_findings: e.target.value })} />
                <Button disabled={!item.conversation_id || add.isPending} onClick={() => add.mutate()}>
                  Add
                </Button>
              </div>
              <p className="mt-2 text-xs text-gray-500">Tip: reviewed evaluations can also be added from the evaluation page; the human result becomes the expected result.</p>
              <ErrorBox error={add.error ?? freeze.error} />
            </Card>
          )}
          <Card title={view === "draft" ? "Draft items" : `Revision items (immutable)`}>
            {!ds ? (
              <Empty>Create a dataset to start.</Empty>
            ) : !items.data?.items.length ? (
              <Empty>No items.</Empty>
            ) : (
              <table className="w-full">
                <thead className="border-b border-gray-100">
                  <tr>
                    {["Conversation", "Expected label", "Expected score", "Expected findings", "Human label", ""].map((h) => (
                      <th key={h} className={th}>
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-50">
                  {items.data.items.map((i) => (
                    <tr key={i.id}>
                      <td className={td}>{i.subject || i.conversation_id.slice(0, 8)}</td>
                      <td className={td}>
                        <LabelBadge label={i.expected_label} />
                      </td>
                      <td className={`${td} tabular`}>{i.expected_score}</td>
                      <td className={`${td} text-xs`}>{i.expected_findings.join(", ") || "–"}</td>
                      <td className={td}>{i.human_label ? <LabelBadge label={i.human_label} /> : "–"}</td>
                      <td className={td}>
                        {view === "draft" && writable && (
                          <button className="text-xs text-red-600 hover:underline" onClick={() => removeItem.mutate(i.id)}>
                            remove
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
