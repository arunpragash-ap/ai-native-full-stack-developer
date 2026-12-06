"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { ModelConfig } from "@/lib/types";

export interface FilterState {
  date_from: string;
  date_to: string;
  channel: string;
  config_id: string;
  criterion: string;
}

export const emptyFilters: FilterState = { date_from: "", date_to: "", channel: "", config_id: "", criterion: "" };

export function toQuery(f: FilterState, extra: Record<string, string> = {}) {
  const p = new URLSearchParams();
  Object.entries({ ...f, ...extra }).forEach(([k, v]) => v && p.set(k, v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

const CRITERIA = ["response_accuracy", "policy_compliance", "communication_quality", "problem_resolution", "knowledge_grounding"];
const input = "rounded-md border border-gray-300 px-2 py-1 text-sm";

export function Filters({ value, onChange, criterion = false }: { value: FilterState; onChange: (f: FilterState) => void; criterion?: boolean }) {
  const configs = useQuery({ queryKey: ["configs"], queryFn: () => api<{ items: ModelConfig[] }>("/api/model-configs") });
  const set = (k: keyof FilterState) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => onChange({ ...value, [k]: e.target.value });
  return (
    <div className="mb-4 flex flex-wrap items-center gap-2 text-sm">
      <label className="text-gray-500">From</label>
      <input type="date" className={input} value={value.date_from} onChange={set("date_from")} />
      <label className="text-gray-500">To</label>
      <input type="date" className={input} value={value.date_to} onChange={set("date_to")} />
      <select className={input} value={value.channel} onChange={set("channel")}>
        <option value="">All channels</option>
        <option value="phone">Phone</option>
        <option value="email">Email</option>
        <option value="chat">Chat</option>
      </select>
      <select className={input} value={value.config_id} onChange={set("config_id")}>
        <option value="">All model configs</option>
        {configs.data?.items.map((c) => (
          <option key={c.id} value={c.id}>
            {c.name}
          </option>
        ))}
      </select>
      {criterion && (
        <select className={input} value={value.criterion} onChange={set("criterion")}>
          <option value="">All criteria</option>
          {CRITERIA.map((c) => (
            <option key={c} value={c}>
              {c.replaceAll("_", " ")}
            </option>
          ))}
        </select>
      )}
      {Object.values(value).some(Boolean) && (
        <button className="text-indigo-600 hover:underline" onClick={() => onChange(emptyFilters)}>
          Clear
        </button>
      )}
    </div>
  );
}
