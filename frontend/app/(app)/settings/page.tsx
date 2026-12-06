"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { useState } from "react";
import Link from "next/link";
import { Badge, Button, Card, Empty, ErrorBox, LabelBadge, PageHeader, td, th } from "@/components/ui";
import { api, fmt } from "@/lib/api";
import type { Conversation, Label, ModelConfig } from "@/lib/types";
import { can, useMe } from "../../providers";

const input = "rounded-md border border-gray-300 px-2 py-1.5 text-sm";
const TABS = [
  ["configs", "Model configurations"],
  ["models", "Model registry"],
  ["prompts", "Prompts"],
  ["criteria", "Evaluation criteria"],
] as const;
type Tab = (typeof TABS)[number][0];

export default function SettingsPage() {
  const [tab, setTab] = useState<Tab>("configs");
  return (
    <div>
      <PageHeader title="Configuration" subtitle="Versioned evaluation setup. Published prompt and criteria versions are immutable; every evaluation stores the exact versions it used." />
      <div className="mb-4 flex gap-1 border-b border-gray-200">
        {TABS.map(([k, label]) => (
          <button key={k} onClick={() => setTab(k)} className={clsx("-mb-px border-b-2 px-3 py-2 text-sm", tab === k ? "border-indigo-600 font-medium text-indigo-700" : "border-transparent text-gray-600 hover:text-gray-900")}>
            {label}
          </button>
        ))}
      </div>
      {tab === "configs" && <Configs />}
      {tab === "models" && <Models />}
      {tab === "prompts" && <Prompts />}
      {tab === "criteria" && <Criteria />}
    </div>
  );
}

// ---------------- model configs ----------------

interface LlmModel {
  id: string;
  key: string;
  display_name: string;
  provider: string;
  model_id: string;
  input_price_per_1k: number;
  output_price_per_1k: number;
  max_tokens: number;
  timeout_s: number;
  fallback_model_key: string | null;
  enabled: boolean;
}
interface PromptRow {
  id: string;
  name: string;
  version: number;
  status: string;
  notes: string | null;
  content_hash: string;
  published_at: string | null;
  templates?: Record<string, string>;
}
interface CriterionRow {
  key: string;
  name: string;
  description: string;
  weight: number;
  pass_threshold: number;
  mandatory: boolean;
  is_compliance: boolean;
}
interface CriteriaVersion {
  id: string;
  version: number;
  status: string;
  pass_threshold: number;
  content_hash: string;
  criteria: CriterionRow[];
}
interface CriteriaSet {
  id: string;
  name: string;
  versions: CriteriaVersion[];
}

function Configs() {
  const me = useMe();
  const qc = useQueryClient();
  const configs = useQuery({ queryKey: ["configs"], queryFn: () => api<{ items: ModelConfig[] }>("/api/model-configs") });
  const models = useQuery({ queryKey: ["models"], queryFn: () => api<{ items: LlmModel[] }>("/api/models") });
  const prompts = useQuery({ queryKey: ["prompts"], queryFn: () => api<{ items: PromptRow[] }>("/api/prompts") });
  const sets = useQuery({ queryKey: ["criteria"], queryFn: () => api<{ items: CriteriaSet[] }>("/api/criteria-sets") });
  const [form, setForm] = useState({ name: "", llm_model_id: "", prompt_version_id: "", criteria_set_version_id: "", temperature: 0 });
  const create = useMutation({
    mutationFn: () => api("/api/model-configs", { method: "POST", json: { ...form, temperature: Number(form.temperature) } }),
    onSuccess: () => {
      setForm({ ...form, name: "" });
      qc.invalidateQueries({ queryKey: ["configs"] });
    },
  });
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setForm({ ...form, [k]: e.target.value });
  return (
    <div className="space-y-4">
      <Card title="Configurations">
        <p className="mb-2 text-xs text-gray-500">
          A configuration is model + prompt version + criteria version + temperature. It is immutable; the hash identifies it in regression runs. Production changes only through the gated
          promotion on the Regression page.
        </p>
        <table className="w-full">
          <thead className="border-b border-gray-100">
            <tr>
              {["Name", "Model", "Prompt", "Criteria", "Temp.", "Hash", ""].map((h) => (
                <th key={h} className={th}>
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-50">
            {configs.data?.items.map((c) => (
              <tr key={c.id}>
                <td className={`${td} font-medium`}>{c.name}</td>
                <td className={td}>
                  {c.model?.display_name} <code className="text-xs text-gray-500">{c.model?.provider}</code>
                </td>
                <td className={td}>
                  {c.prompt?.name} v{c.prompt?.version}
                </td>
                <td className={td}>v{c.criteria_version}</td>
                <td className={`${td} tabular`}>{c.temperature}</td>
                <td className={td}>
                  <code className="text-xs">{c.config_hash.slice(0, 12)}</code>
                </td>
                <td className={td}>{c.is_production && <Badge tone="blue">production</Badge>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      {can(me, "config:write") && (
        <Card title="New configuration">
          <div className="flex flex-wrap gap-2">
            <input className={input} placeholder="Name" value={form.name} onChange={set("name")} />
            <select className={input} value={form.llm_model_id} onChange={set("llm_model_id")}>
              <option value="">Model…</option>
              {models.data?.items.filter((m) => m.enabled).map((m) => (
                <option key={m.id} value={m.id}>
                  {m.display_name} ({m.provider})
                </option>
              ))}
            </select>
            <select className={input} value={form.prompt_version_id} onChange={set("prompt_version_id")}>
              <option value="">Prompt version…</option>
              {prompts.data?.items.filter((p) => p.status === "published").map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} v{p.version}
                </option>
              ))}
            </select>
            <select className={input} value={form.criteria_set_version_id} onChange={set("criteria_set_version_id")}>
              <option value="">Criteria version…</option>
              {sets.data?.items.flatMap((s) =>
                s.versions.filter((v) => v.status === "published").map((v) => (
                  <option key={v.id} value={v.id}>
                    {s.name} v{v.version}
                  </option>
                )),
              )}
            </select>
            <label className="flex items-center gap-1 text-sm">
              temp <input type="number" step={0.1} min={0} max={1} className={`${input} w-20`} value={form.temperature} onChange={set("temperature")} />
            </label>
            <Button disabled={!form.name || !form.llm_model_id || !form.prompt_version_id || !form.criteria_set_version_id} onClick={() => create.mutate()}>
              Create
            </Button>
          </div>
          <ErrorBox error={create.error} />
        </Card>
      )}
    </div>
  );
}

// ---------------- model registry ----------------

function Models() {
  const me = useMe();
  const qc = useQueryClient();
  const models = useQuery({ queryKey: ["models"], queryFn: () => api<{ items: LlmModel[] }>("/api/models") });
  const blank = { key: "", display_name: "", provider: "bedrock", model_id: "", input_price_per_1k: 0, output_price_per_1k: 0, max_tokens: 2048, timeout_s: 60, fallback_model_key: "" };
  const [form, setForm] = useState(blank);
  const create = useMutation({
    mutationFn: () =>
      api("/api/models", {
        method: "POST",
        json: { ...form, input_price_per_1k: Number(form.input_price_per_1k), output_price_per_1k: Number(form.output_price_per_1k), max_tokens: Number(form.max_tokens), timeout_s: Number(form.timeout_s), fallback_model_key: form.fallback_model_key || null },
      }),
    onSuccess: () => {
      setForm(blank);
      qc.invalidateQueries({ queryKey: ["models"] });
    },
  });
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setForm({ ...form, [k]: e.target.value });
  return (
    <div className="space-y-4">
      <Card title="Registered models">
        <p className="mb-2 text-xs text-gray-500">Editing a model that is already used creates a new registry row, so the price and model history of past evaluations stays correct.</p>
        <table className="w-full">
          <thead className="border-b border-gray-100">
            <tr>
              {["Key", "Name", "Provider", "Model ID", "$/1k in", "$/1k out", "Max tokens", "Timeout", "Fallback", ""].map((h) => (
                <th key={h} className={th}>
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-50">
            {models.data?.items.map((m) => (
              <tr key={m.id} className={m.enabled ? "" : "opacity-50"}>
                <td className={td}>
                  <code className="text-xs">{m.key}</code>
                </td>
                <td className={td}>{m.display_name}</td>
                <td className={td}>
                  <Badge tone={m.provider === "bedrock" ? "amber" : m.provider === "mock" ? "violet" : "gray"}>{m.provider}</Badge>
                </td>
                <td className={td}>
                  <code className="text-xs">{m.model_id}</code>
                </td>
                <td className={`${td} tabular`}>{m.input_price_per_1k}</td>
                <td className={`${td} tabular`}>{m.output_price_per_1k}</td>
                <td className={`${td} tabular`}>{m.max_tokens}</td>
                <td className={`${td} tabular`}>{m.timeout_s}s</td>
                <td className={td}>{m.fallback_model_key ?? "–"}</td>
                <td className={td}>{!m.enabled && <Badge>superseded</Badge>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      {can(me, "config:write") && (
        <Card title="Add model">
          <div className="flex flex-wrap gap-2">
            <input className={input} placeholder="key (e.g. bedrock-sonnet)" value={form.key} onChange={set("key")} />
            <input className={input} placeholder="Display name" value={form.display_name} onChange={set("display_name")} />
            <select className={input} value={form.provider} onChange={set("provider")}>
              <option value="bedrock">bedrock</option>
              <option value="ollama">ollama</option>
              <option value="mock">mock</option>
            </select>
            <input className={`${input} w-72`} placeholder="Provider model ID / inference profile" value={form.model_id} onChange={set("model_id")} />
            <label className="flex items-center gap-1 text-sm">
              $/1k in <input type="number" step="0.0001" className={`${input} w-24`} value={form.input_price_per_1k} onChange={set("input_price_per_1k")} />
            </label>
            <label className="flex items-center gap-1 text-sm">
              $/1k out <input type="number" step="0.0001" className={`${input} w-24`} value={form.output_price_per_1k} onChange={set("output_price_per_1k")} />
            </label>
            <input className={input} placeholder="fallback key (optional)" value={form.fallback_model_key} onChange={set("fallback_model_key")} />
            <Button disabled={!form.key || !form.display_name || !form.model_id} onClick={() => create.mutate()}>
              Add
            </Button>
          </div>
          <ErrorBox error={create.error} />
        </Card>
      )}
    </div>
  );
}

// ---------------- prompts ----------------

function Prompts() {
  const me = useMe();
  const qc = useQueryClient();
  const [open, setOpen] = useState<string | null>(null);
  const [draft, setDraft] = useState<Record<string, string> | null>(null);
  const list = useQuery({ queryKey: ["prompts"], queryFn: () => api<{ items: PromptRow[] }>("/api/prompts") });
  const detail = useQuery({ queryKey: ["prompt", open], queryFn: () => api<PromptRow>(`/api/prompts/${open}`), enabled: !!open });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["prompts"] });
    qc.invalidateQueries({ queryKey: ["prompt"] });
  };
  const newVersion = useMutation({
    mutationFn: (p: PromptRow) => api<PromptRow>("/api/prompts", { method: "POST", json: { name: p.name, templates: p.templates, notes: `based on v${p.version}` } }),
    onSuccess: (p) => {
      setOpen(p.id);
      setDraft(null);
      refresh();
    },
  });
  const save = useMutation({
    mutationFn: () => api<PromptRow>(`/api/prompts/${open}`, { method: "PUT", json: { name: detail.data!.name, templates: draft, notes: detail.data!.notes } }),
    onSuccess: () => {
      setDraft(null);
      refresh();
    },
  });
  const publish = useMutation({ mutationFn: () => api(`/api/prompts/${open}/publish`, { method: "POST" }), onSuccess: refresh });
  const p = detail.data;
  const editable = can(me, "config:write") && p?.status === "draft";
  const templates = draft ?? p?.templates ?? {};
  return (
    <div className="grid gap-4 lg:grid-cols-4">
      <Card title="Versions">
        <ul className="space-y-1">
          {list.data?.items.map((x) => (
            <li key={x.id}>
              <button
                onClick={() => {
                  setOpen(x.id);
                  setDraft(null);
                }}
                className={`flex w-full items-center justify-between rounded-md px-2 py-1 text-left text-sm ${x.id === open ? "bg-indigo-50" : "hover:bg-gray-50"}`}
              >
                <span>
                  {x.name} v{x.version}
                </span>
                <Badge tone={x.status === "published" ? "green" : "amber"}>{x.status}</Badge>
              </button>
            </li>
          ))}
        </ul>
      </Card>
      <div className="lg:col-span-3">
        {!p ? (
          <Card>
            <Empty>Select a prompt version.</Empty>
          </Card>
        ) : (
          <Card
            title={
              <span>
                {p.name} v{p.version} <code className="ml-2 text-xs font-normal text-gray-500">{p.content_hash.slice(0, 12)}</code>
              </span>
            }
            actions={
              can(me, "config:write") && (
                <>
                  {p.status === "published" && (
                    <Button variant="secondary" onClick={() => newVersion.mutate(p)}>
                      New draft from this
                    </Button>
                  )}
                  {editable && draft && <Button onClick={() => save.mutate()}>Save draft</Button>}
                  {editable && !draft && <Button onClick={() => publish.mutate()}>Publish</Button>}
                </>
              )
            }
          >
            <div className="mb-2 text-xs text-gray-500">
              {p.status === "published" ? `Published ${fmt.date(p.published_at)}. Immutable.` : "Draft. Editable until published."} {p.notes}
            </div>
            <ErrorBox error={save.error ?? publish.error ?? newVersion.error} />
            {can(me, "config:write") && <PromptTest promptId={p.id} unsaved={!!draft} isDraft={p.status === "draft"} />}
            <div className="space-y-3">
              {Object.entries(templates).map(([stage, text]) => (
                <div key={stage}>
                  <div className="mb-1 text-xs font-semibold uppercase text-gray-500">{stage}</div>
                  <textarea
                    readOnly={!editable}
                    className={clsx("w-full rounded-md border p-2 font-mono text-xs", editable ? "border-gray-300" : "border-gray-100 bg-gray-50")}
                    rows={Math.min(14, text.split("\n").length + 1)}
                    value={text}
                    onChange={(e) => setDraft({ ...templates, [stage]: e.target.value })}
                  />
                </div>
              ))}
            </div>
          </Card>
        )}
      </div>
    </div>
  );
}

// Runs this prompt version on one conversation as a prompt_test job (never production) and compares
// the result with the conversation's latest production evaluation.
interface PromptTestRow {
  job_id: string;
  status: string;
  error: string | null;
  conversation_id: string;
  conversation_subject: string | null;
  base_config: string;
  prompt_hash: string;
  created_at: string;
  evaluation: { id: string; overall_score: number; compliance_label: Label; cost_usd: number; latency_ms: number } | null;
}

function PromptTest({ promptId, unsaved, isDraft }: { promptId: string; unsaved: boolean; isDraft: boolean }) {
  const qc = useQueryClient();
  const [conv, setConv] = useState("");
  const [base, setBase] = useState("");
  const convs = useQuery({ queryKey: ["pg-convs"], queryFn: () => api<{ items: Conversation[] }>("/api/conversations?limit=200") });
  const configs = useQuery({ queryKey: ["configs"], queryFn: () => api<{ items: ModelConfig[] }>("/api/model-configs") });
  const tests = useQuery({
    queryKey: ["prompt-tests", promptId],
    queryFn: () => api<{ items: PromptTestRow[] }>(`/api/prompts/${promptId}/tests`),
    refetchInterval: (q) => (q.state.data?.items.some((t) => !["succeeded", "failed", "cancelled"].includes(t.status)) ? 1000 : false),
  });
  const latest = tests.data?.items[0];
  const prodEval = useQuery({
    queryKey: ["conversation", latest?.conversation_id],
    queryFn: () => api<Conversation>(`/api/conversations/${latest!.conversation_id}`),
    enabled: !!latest?.evaluation,
  });
  const production = prodEval.data?.evaluations?.find((e) => e.purpose === "production");
  const run = useMutation({
    mutationFn: () => api(`/api/prompts/${promptId}/test`, { method: "POST", json: { conversation_id: conv, base_config_id: base || undefined } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["prompt-tests", promptId] }),
  });
  return (
    <div className="mb-4 rounded-md border border-indigo-100 bg-indigo-50/40 p-3">
      <div className="mb-2 text-sm font-medium">
        {isDraft ? "Test this draft before publishing" : "Test this prompt version"}{" "}
        <span className="font-normal text-gray-500">(runs as a prompt test; never counted in dashboards, reports or the review queue)</span>
      </div>
      <div className="flex flex-wrap gap-2">
        <select className={`${input} min-w-64 flex-1`} value={conv} onChange={(e) => setConv(e.target.value)}>
          <option value="">Conversation…</option>
          {convs.data?.items.map((c) => (
            <option key={c.id} value={c.id}>
              {c.subject || c.external_id || c.id.slice(0, 8)}
            </option>
          ))}
        </select>
        <select className={input} value={base} onChange={(e) => setBase(e.target.value)} title="Model, criteria and temperature come from this configuration">
          <option value="">Base: production configuration</option>
          {configs.data?.items.map((c) => (
            <option key={c.id} value={c.id}>
              Base: {c.name}
            </option>
          ))}
        </select>
        <Button disabled={!conv || unsaved || run.isPending} onClick={() => run.mutate()} title={unsaved ? "Save the draft first" : undefined}>
          Run test
        </Button>
      </div>
      {unsaved && <div className="mt-1 text-xs text-amber-700">Save the draft first: the test uses the saved version.</div>}
      <ErrorBox error={run.error} />
      {latest && (
        <div className="mt-3 rounded-md bg-white p-3 text-sm ring-1 ring-gray-100">
          <div className="flex flex-wrap items-center gap-3">
            <span className="text-gray-500">Latest test on</span> <b>{latest.conversation_subject}</b>
            <span className="text-xs text-gray-400">{latest.base_config}</span>
            {!latest.evaluation && <Badge tone={latest.status === "failed" ? "red" : "amber"}>{latest.status}</Badge>}
          </div>
          {latest.error && <div className="mt-1 text-xs text-red-700">{latest.error}</div>}
          {latest.evaluation && (
            <table className="mt-2 w-full">
              <thead>
                <tr>
                  {["", "Score", "Label", "Cost", "Latency", ""].map((h, i) => (
                    <th key={i} className={th}>
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td className={`${td} font-medium`}>This prompt</td>
                  <td className={`${td} tabular`}>{latest.evaluation.overall_score.toFixed(1)}</td>
                  <td className={td}>
                    <LabelBadge label={latest.evaluation.compliance_label} />
                  </td>
                  <td className={`${td} tabular`}>{fmt.usd(latest.evaluation.cost_usd)}</td>
                  <td className={`${td} tabular`}>{(latest.evaluation.latency_ms / 1000).toFixed(2)}s</td>
                  <td className={td}>
                    <Link className="text-xs text-indigo-600 hover:underline" href={`/evaluations/${latest.evaluation.id}`}>
                      full result
                    </Link>{" "}
                    ·{" "}
                    <Link className="text-xs text-indigo-600 hover:underline" href={`/executions/${latest.job_id}`}>
                      trace
                    </Link>
                  </td>
                </tr>
                <tr>
                  <td className={`${td} text-gray-500`}>Latest production result</td>
                  {production ? (
                    <>
                      <td className={`${td} tabular`}>{production.overall_score.toFixed(1)}</td>
                      <td className={td}>
                        <LabelBadge label={production.compliance_label} />
                      </td>
                      <td className={td} colSpan={2}>
                        <span className="text-xs text-gray-500">{production.config_name}</span>
                      </td>
                      <td className={td}>
                        <Link className="text-xs text-indigo-600 hover:underline" href={`/evaluations/${production.id}`}>
                          open
                        </Link>
                      </td>
                    </>
                  ) : (
                    <td className={`${td} text-xs text-gray-400`} colSpan={5}>
                      conversation not evaluated in production
                    </td>
                  )}
                </tr>
              </tbody>
            </table>
          )}
          {tests.data && tests.data.items.length > 1 && (
            <div className="mt-2 text-xs text-gray-500">
              Earlier tests:{" "}
              {tests.data.items.slice(1, 6).map((t) => (
                <span key={t.job_id} className="mr-2">
                  {t.conversation_subject}: {t.evaluation ? `${t.evaluation.overall_score.toFixed(0)} ${t.evaluation.compliance_label}` : t.status}
                </span>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------- criteria ----------------

function Criteria() {
  const me = useMe();
  const qc = useQueryClient();
  const sets = useQuery({ queryKey: ["criteria"], queryFn: () => api<{ items: CriteriaSet[] }>("/api/criteria-sets") });
  const [edit, setEdit] = useState<{ setId: string; versionId?: string; threshold: number; rows: CriterionRow[] } | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["criteria"] });
  const save = useMutation({
    mutationFn: () => {
      const body = { pass_threshold: Number(edit!.threshold), criteria: edit!.rows.map((r) => ({ ...r, weight: Number(r.weight), pass_threshold: Number(r.pass_threshold) })) };
      return edit!.versionId
        ? api(`/api/criteria-versions/${edit!.versionId}`, { method: "PUT", json: body })
        : api(`/api/criteria-sets/${edit!.setId}/versions`, { method: "POST", json: body });
    },
    onSuccess: () => {
      setEdit(null);
      refresh();
    },
  });
  const publish = useMutation({ mutationFn: (id: string) => api(`/api/criteria-versions/${id}/publish`, { method: "POST" }), onSuccess: refresh });
  const writable = can(me, "config:write");
  const upd = (i: number, k: keyof CriterionRow, v: string | boolean) => setEdit((e) => e && { ...e, rows: e.rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)) });

  return (
    <div className="space-y-4">
      <ErrorBox error={save.error ?? publish.error} />
      {sets.data?.items.map((s) => (
        <Card key={s.id} title={s.name}>
          {s.versions.map((v) => {
            const editing = edit?.versionId === v.id;
            return (
              <div key={v.id} className="mb-4">
                <div className="mb-1 flex items-center gap-2 text-sm">
                  <b>v{v.version}</b> <Badge tone={v.status === "published" ? "green" : "amber"}>{v.status}</Badge>
                  <span className="text-gray-500">overall pass ≥ {v.pass_threshold}</span>
                  <code className="text-xs text-gray-400">{v.content_hash.slice(0, 12)}</code>
                  {writable && (
                    <span className="ml-auto flex gap-2">
                      {v.status === "published" && !edit && (
                        <Button variant="secondary" onClick={() => setEdit({ setId: s.id, threshold: v.pass_threshold, rows: v.criteria.map((c) => ({ ...c })) })}>
                          New draft version
                        </Button>
                      )}
                      {v.status === "draft" && !edit && (
                        <>
                          <Button variant="secondary" onClick={() => setEdit({ setId: s.id, versionId: v.id, threshold: v.pass_threshold, rows: v.criteria.map((c) => ({ ...c })) })}>
                            Edit
                          </Button>
                          <Button onClick={() => publish.mutate(v.id)}>Publish</Button>
                        </>
                      )}
                    </span>
                  )}
                </div>
                {!editing && <CriteriaTable rows={v.criteria} />}
              </div>
            );
          })}
          {edit?.setId === s.id && (
            <div className="rounded-md border border-indigo-200 bg-indigo-50/40 p-3">
              <div className="mb-2 flex items-center gap-2 text-sm font-medium">
                {edit.versionId ? "Edit draft" : "New draft version"} · overall pass ≥
                <input type="number" className={`${input} w-20`} value={edit.threshold} onChange={(e) => setEdit({ ...edit, threshold: Number(e.target.value) })} />
              </div>
              <table className="w-full">
                <thead>
                  <tr>
                    {["Key", "Name", "Description", "Weight", "Pass ≥", "Mandatory", "Compliance", ""].map((h) => (
                      <th key={h} className={th}>
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {edit.rows.map((r, i) => (
                    <tr key={i}>
                      <td className="p-1">
                        <input className={`${input} w-40`} value={r.key} onChange={(e) => upd(i, "key", e.target.value)} />
                      </td>
                      <td className="p-1">
                        <input className={`${input} w-40`} value={r.name} onChange={(e) => upd(i, "name", e.target.value)} />
                      </td>
                      <td className="p-1">
                        <input className={`${input} w-full`} value={r.description} onChange={(e) => upd(i, "description", e.target.value)} />
                      </td>
                      <td className="p-1">
                        <input type="number" step={0.5} className={`${input} w-16`} value={r.weight} onChange={(e) => upd(i, "weight", e.target.value)} />
                      </td>
                      <td className="p-1">
                        <input type="number" className={`${input} w-16`} value={r.pass_threshold} onChange={(e) => upd(i, "pass_threshold", e.target.value)} />
                      </td>
                      <td className="p-1 text-center">
                        <input type="checkbox" checked={r.mandatory} onChange={(e) => upd(i, "mandatory", e.target.checked)} />
                      </td>
                      <td className="p-1 text-center">
                        <input type="checkbox" checked={r.is_compliance} onChange={(e) => upd(i, "is_compliance", e.target.checked)} />
                      </td>
                      <td className="p-1">
                        <button className="text-xs text-red-600" onClick={() => setEdit({ ...edit, rows: edit.rows.filter((_, j) => j !== i) })}>
                          remove
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="mt-2 flex gap-2">
                <Button variant="secondary" onClick={() => setEdit({ ...edit, rows: [...edit.rows, { key: "", name: "", description: "", weight: 1, pass_threshold: 60, mandatory: false, is_compliance: false }] })}>
                  Add criterion
                </Button>
                <Button onClick={() => save.mutate()} disabled={save.isPending}>
                  Save draft
                </Button>
                <Button variant="ghost" onClick={() => setEdit(null)}>
                  Cancel
                </Button>
              </div>
            </div>
          )}
        </Card>
      ))}
    </div>
  );
}

function CriteriaTable({ rows }: { rows: CriterionRow[] }) {
  return (
    <table className="w-full">
      <thead className="border-b border-gray-100">
        <tr>
          {["Criterion", "Description", "Weight", "Pass ≥", ""].map((h) => (
            <th key={h} className={th}>
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody className="divide-y divide-gray-50">
        {rows.map((c) => (
          <tr key={c.key}>
            <td className={`${td} font-medium`}>{c.name}</td>
            <td className={`${td} text-gray-600`}>{c.description}</td>
            <td className={`${td} tabular`}>{c.weight}</td>
            <td className={`${td} tabular`}>{c.pass_threshold}</td>
            <td className={td}>
              {c.mandatory && <Badge tone="violet">mandatory</Badge>} {c.is_compliance && <Badge tone="blue">compliance</Badge>}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
