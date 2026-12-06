"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { use, useState } from "react";
import { Citations, MessageRefs } from "@/components/evidence";
import { Transcript } from "@/components/transcript";
import { Badge, Button, Card, ErrorBox, LabelBadge, PageHeader, ScoreBar, Spinner, VerdictBadge } from "@/components/ui";
import { api, fmt } from "@/lib/api";
import type { Evaluation } from "@/lib/types";
import { can, useMe } from "../../../providers";

type Decision = "approved" | "rejected" | "corrected";

export default function EvaluationPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const me = useMe();
  const qc = useQueryClient();
  const [focus, setFocus] = useState<string[]>([]);
  const [overrides, setOverrides] = useState<Record<string, { score: number; comment: string }>>({});
  const [itemDecisions, setItemDecisions] = useState<Record<string, { type: "claim" | "finding"; decision: "confirm" | "reject" }>>({});
  const [feedback, setFeedback] = useState("");
  const [datasetId, setDatasetId] = useState("");
  const datasets = useQuery({
    queryKey: ["datasets"],
    queryFn: () => api<{ items: { id: string; name: string }[] }>("/api/datasets"),
    enabled: can(me, "dataset:write"),
  });
  const addToDataset = useMutation({
    mutationFn: () => api(`/api/datasets/${datasetId}/items/from-evaluation/${id}`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["datasets"] }),
  });
  const { data: ev, error } = useQuery({ queryKey: ["evaluation", id], queryFn: () => api<Evaluation>(`/api/evaluations/${id}`) });

  const submit = useMutation({
    mutationFn: (decision: Decision) =>
      api(`/api/evaluations/${id}/reviews`, {
        method: "POST",
        json: {
          decision,
          feedback: feedback || undefined,
          overrides: Object.entries(overrides).map(([criterion_score_id, o]) => ({ criterion_score_id, score: o.score, comment: o.comment || undefined })),
          item_decisions: Object.entries(itemDecisions).map(([item_id, d]) => ({ item_id, item_type: d.type, decision: d.decision })),
        },
      }),
    onSuccess: () => {
      setOverrides({});
      setItemDecisions({});
      setFeedback("");
      qc.invalidateQueries({ queryKey: ["evaluation", id] });
    },
  });

  if (error) return <ErrorBox error={error} />;
  if (!ev) return <Spinner />;
  const canReview = can(me, "review:write");
  const showFocus = (ids: string[]) => {
    setFocus(ids);
    document.getElementById(`msg-${ids[0]}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
  };
  const toggleItem = (itemId: string, type: "claim" | "finding", decision: "confirm" | "reject") =>
    setItemDecisions((s) => {
      const next = { ...s };
      if (next[itemId]?.decision === decision) delete next[itemId];
      else next[itemId] = { type, decision };
      return next;
    });
  const decisionButtons = (itemId: string, type: "claim" | "finding") =>
    canReview && (
      <span className="ml-auto flex gap-1">
        {(["confirm", "reject"] as const).map((d) => (
          <button
            key={d}
            onClick={() => toggleItem(itemId, type, d)}
            className={`rounded px-1.5 py-0.5 text-xs ring-1 ${itemDecisions[itemId]?.decision === d ? (d === "reject" ? "bg-red-600 text-white ring-red-600" : "bg-emerald-600 text-white ring-emerald-600") : "text-gray-600 ring-gray-200 hover:bg-gray-50"}`}
          >
            {d}
          </button>
        ))}
      </span>
    );

  return (
    <div>
      <PageHeader
        title={ev.conversation.subject || "Evaluation"}
        subtitle={
          <span>
            <Link href={`/conversations/${ev.conversation_id}`} className="text-indigo-600 hover:underline">
              Conversation
            </Link>{" "}
            · {ev.config.name} · model <code>{ev.config.model.model_id}</code> · prompt {ev.config.prompt.name} v{ev.config.prompt.version} · criteria v{ev.config.criteria_version}
            {ev.purpose !== "production" && <> · <Badge tone="violet">{ev.purpose}</Badge></>}
          </span>
        }
        actions={
          <Link href={`/executions/${ev.job_id}`}>
            <Button variant="secondary">AI execution trace</Button>
          </Link>
        }
      />

      <div className="mb-4 grid gap-3 md:grid-cols-2">
        <Card title="AI result (unchanged by review)">
          <div className="flex items-center gap-4">
            <div className="tabular text-3xl font-semibold">{ev.overall_score.toFixed(1)}</div>
            <div className="space-y-1">
              <LabelBadge label={ev.compliance_label} /> <Badge tone={ev.passed ? "green" : "red"}>{ev.passed ? "passed" : "failed"}</Badge>
              {ev.injection_flag && <Badge tone="amber" title="Transcript contained instructions aimed at the AI; they were ignored">injection attempt</Badge>}
              <div className="text-xs text-gray-500">
                {ev.input_tokens + ev.output_tokens} tokens · {fmt.usd(ev.cost_usd)} · {(ev.latency_ms / 1000).toFixed(1)}s
              </div>
            </div>
          </div>
          {ev.summary && <p className="mt-2 text-sm text-gray-700">{ev.summary}</p>}
          {ev.validation_warnings.length > 0 && (
            <div className="mt-2 text-xs text-amber-700">Output validation: {ev.validation_warnings.join("; ")}</div>
          )}
        </Card>
        <Card title="Human review">
          {ev.review ? (
            <div className="flex items-center gap-4">
              <div className="tabular text-3xl font-semibold">{ev.review.human_overall_score.toFixed(1)}</div>
              <div className="space-y-1">
                <LabelBadge label={ev.review.human_label} /> <Badge tone="blue">{ev.review.decision}</Badge>
                <div className="text-xs text-gray-500">{fmt.date(ev.review.created_at)}</div>
              </div>
              {ev.review.feedback && <p className="text-sm text-gray-700">“{ev.review.feedback}”</p>}
            </div>
          ) : (
            <div className="text-sm text-gray-500">Not reviewed yet.</div>
          )}
          {ev.review && can(me, "dataset:write") && (
            <div className="mt-3 flex items-center gap-2 border-t border-gray-100 pt-3 text-sm">
              <span className="text-gray-500">Add to dataset (human result becomes expected):</span>
              <select className="rounded-md border border-gray-300 px-2 py-1 text-sm" value={datasetId} onChange={(e) => setDatasetId(e.target.value)}>
                <option value="">Choose…</option>
                {datasets.data?.items.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
              <Button variant="secondary" disabled={!datasetId || addToDataset.isPending} onClick={() => addToDataset.mutate()}>
                Add
              </Button>
              {addToDataset.isSuccess && <span className="text-emerald-700">Added to draft</span>}
              <ErrorBox error={addToDataset.error} />
            </div>
          )}
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-5">
        <div className="space-y-4 lg:col-span-3">
          <Card title="Criteria scores">
            <ul className="divide-y divide-gray-100">
              {ev.criterion_scores.map((s) => {
                const human = ev.review?.overrides.find((o) => o.criterion_score_id === s.id);
                return (
                  <li key={s.id} className="py-2">
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-medium">{s.name}</span>
                      {s.mandatory && <Badge tone="violet">mandatory</Badge>}
                      {s.evidence_status === "insufficient" && <Badge tone="amber">insufficient evidence</Badge>}
                      <span className="text-xs text-gray-400">weight {s.weight}</span>
                      <span className="ml-auto">
                        <ScoreBar score={s.score} threshold={ev.config.pass_threshold} />
                      </span>
                    </div>
                    <p className="mt-0.5 text-sm text-gray-600">{s.explanation}</p>
                    {s.model_score != null && s.model_score !== s.score && (
                      <p className="text-xs text-amber-700">
                        Model scored {s.model_score}; lowered to {s.score} because of a supported policy finding.
                        Rejecting that finding in review restores the model score.
                      </p>
                    )}
                    <div className="flex items-center gap-3">
                      <MessageRefs ids={s.message_ids} onFocus={showFocus} />
                      <Citations citations={s.citations} />
                    </div>
                    {human && (
                      <div className="mt-1 text-xs text-sky-700">
                        Human: {human.score}
                        {human.comment ? ` · ${human.comment}` : ""}
                      </div>
                    )}
                    {canReview && (
                      <div className="mt-1 flex items-center gap-2 text-xs">
                        <span className="text-gray-500">Override</span>
                        <input
                          type="number"
                          min={0}
                          max={100}
                          className="w-16 rounded border border-gray-300 px-1 py-0.5"
                          value={overrides[s.id]?.score ?? ""}
                          onChange={(e) =>
                            setOverrides((o) => {
                              const next = { ...o };
                              if (e.target.value === "") delete next[s.id];
                              else next[s.id] = { score: Number(e.target.value), comment: o[s.id]?.comment ?? "" };
                              return next;
                            })
                          }
                        />
                        {overrides[s.id] && (
                          <input
                            placeholder="reason"
                            className="flex-1 rounded border border-gray-300 px-1 py-0.5"
                            value={overrides[s.id].comment}
                            onChange={(e) => setOverrides((o) => ({ ...o, [s.id]: { ...o[s.id], comment: e.target.value } }))}
                          />
                        )}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </Card>

          <Card title={`Policy findings (${ev.findings.length})`}>
            {!ev.findings.length ? (
              <div className="text-sm text-gray-500">No policy violations detected.</div>
            ) : (
              <ul className="space-y-3">
                {ev.findings.map((f) => (
                  <li key={f.id} className="rounded-md border border-gray-100 p-2">
                    <div className="flex items-center gap-2">
                      <Badge tone={f.severity === "high" ? "red" : f.severity === "medium" ? "amber" : "gray"}>{f.severity}</Badge>
                      <span className="text-sm font-medium">{f.title}</span>
                      {f.evidence_status === "insufficient" && <Badge tone="amber">insufficient evidence</Badge>}
                      <span className="text-xs text-gray-400">{Math.round(f.confidence * 100)}% conf.</span>
                      {decisionButtons(f.id, "finding")}
                    </div>
                    <p className="mt-0.5 text-sm text-gray-600">{f.description}</p>
                    <div className="flex items-center gap-3">
                      <MessageRefs ids={f.message_ids} onFocus={showFocus} />
                      <Citations citations={f.citations} />
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card title={`Factual claims (${ev.claims.length})`}>
            <ul className="space-y-3">
              {ev.claims.map((c) => (
                <li key={c.id}>
                  <div className="flex items-center gap-2">
                    <VerdictBadge verdict={c.verdict} />
                    <span className="text-sm">{c.text}</span>
                    {decisionButtons(c.id, "claim")}
                  </div>
                  <p className="text-xs text-gray-500">{c.explanation}</p>
                  <div className="flex items-center gap-3">
                    <MessageRefs ids={c.message_ids} onFocus={showFocus} />
                    <Citations citations={c.citations} />
                  </div>
                </li>
              ))}
            </ul>
          </Card>

          {canReview && (
            <Card title="Submit review">
              <textarea
                className="w-full rounded-md border border-gray-300 p-2 text-sm"
                rows={3}
                placeholder="Feedback for the agent (visible to them once reviewed)"
                value={feedback}
                onChange={(e) => setFeedback(e.target.value)}
              />
              <div className="mt-2 flex gap-2">
                <Button onClick={() => submit.mutate("approved")} disabled={submit.isPending}>
                  Approve AI result
                </Button>
                <Button variant="secondary" onClick={() => submit.mutate("corrected")} disabled={submit.isPending || (!Object.keys(overrides).length && !Object.keys(itemDecisions).length)}>
                  Submit corrections
                </Button>
                <Button variant="danger" onClick={() => submit.mutate("rejected")} disabled={submit.isPending}>
                  Reject
                </Button>
              </div>
              <ErrorBox error={submit.error} />
            </Card>
          )}
        </div>
        <Card title="Transcript" className="h-fit lg:sticky lg:top-4 lg:col-span-2">
          <Transcript messages={ev.conversation.messages ?? []} highlight={focus} />
        </Card>
      </div>
    </div>
  );
}
