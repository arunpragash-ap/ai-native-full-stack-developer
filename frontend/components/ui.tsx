"use client";

import clsx from "clsx";
import type { ButtonHTMLAttributes, ReactNode } from "react";
import type { Label } from "@/lib/types";

export function Card({ title, actions, children, className }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={clsx("rounded-lg border border-gray-200 bg-white", className)}>
      {(title || actions) && (
        <header className="flex items-center justify-between border-b border-gray-100 px-4 py-3">
          <h2 className="text-sm font-semibold text-gray-900">{title}</h2>
          <div className="flex gap-2">{actions}</div>
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function Button({ variant = "primary", className, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "danger" | "ghost" }) {
  return (
    <button
      {...props}
      className={clsx(
        "inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition disabled:cursor-not-allowed disabled:opacity-50",
        variant === "primary" && "bg-indigo-600 text-white hover:bg-indigo-700",
        variant === "secondary" && "border border-gray-300 bg-white text-gray-800 hover:bg-gray-50",
        variant === "danger" && "bg-red-600 text-white hover:bg-red-700",
        variant === "ghost" && "text-gray-600 hover:bg-gray-100",
        className,
      )}
    />
  );
}

const TONES = {
  gray: "bg-gray-100 text-gray-700 ring-gray-200",
  green: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  amber: "bg-amber-50 text-amber-800 ring-amber-200",
  red: "bg-red-50 text-red-700 ring-red-200",
  blue: "bg-sky-50 text-sky-700 ring-sky-200",
  violet: "bg-violet-50 text-violet-700 ring-violet-200",
} as const;

export function Badge({ tone = "gray", children, title }: { tone?: keyof typeof TONES; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={clsx("inline-flex items-center rounded px-1.5 py-0.5 text-xs font-medium ring-1 ring-inset", TONES[tone])}>
      {children}
    </span>
  );
}

export function LabelBadge({ label }: { label: Label | string }) {
  const tone = label === "violation" ? "red" : label === "needs_review" ? "amber" : "green";
  const text = label === "needs_review" ? "needs review" : label;
  return <Badge tone={tone}>{text}</Badge>;
}

export function VerdictBadge({ verdict }: { verdict: string }) {
  const tone = verdict === "verified" ? "green" : verdict === "contradicted" ? "red" : verdict === "unsupported" ? "amber" : "gray";
  return <Badge tone={tone}>{verdict.replace("_", " ")}</Badge>;
}

export function ScoreBar({ score, threshold }: { score: number; threshold?: number }) {
  const ok = threshold === undefined || score >= threshold;
  return (
    <div className="flex items-center gap-2">
      <div className="relative h-1.5 w-24 rounded bg-gray-100">
        <div className={clsx("h-1.5 rounded", ok ? "bg-emerald-500" : "bg-red-500")} style={{ width: `${Math.max(2, Math.min(100, score))}%` }} />
        {threshold !== undefined && <div className="absolute -top-0.5 h-2.5 w-px bg-gray-500" style={{ left: `${threshold}%` }} />}
      </div>
      <span className="tabular w-10 text-right text-sm font-medium">{score.toFixed(0)}</span>
    </div>
  );
}

export function Stat({ label, value, hint, tone }: { label: string; value: ReactNode; hint?: ReactNode; tone?: "red" | "green" }) {
  return (
    <div className="rounded-lg border border-gray-200 bg-white px-4 py-3">
      <div className="text-xs font-medium uppercase tracking-wide text-gray-500">{label}</div>
      <div className={clsx("tabular mt-1 text-2xl font-semibold", tone === "red" && "text-red-600", tone === "green" && "text-emerald-600")}>{value}</div>
      {hint && <div className="mt-0.5 text-xs text-gray-500">{hint}</div>}
    </div>
  );
}

export function Spinner() {
  return <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-gray-300 border-t-indigo-600" />;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="py-8 text-center text-sm text-gray-500">{children}</div>;
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  const e = error as { message?: string; details?: { reasons?: string[] } };
  return (
    <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
      <div className="font-medium">{e.message ?? "Something went wrong"}</div>
      {e.details?.reasons && (
        <ul className="mt-1 list-disc pl-5">
          {e.details.reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex items-end justify-between gap-4">
      <div>
        <h1 className="text-xl font-semibold text-gray-900">{title}</h1>
        {subtitle && <p className="mt-0.5 text-sm text-gray-500">{subtitle}</p>}
      </div>
      <div className="flex gap-2">{actions}</div>
    </div>
  );
}

export const th = "px-3 py-2 text-left text-xs font-medium uppercase tracking-wide text-gray-500";
export const td = "px-3 py-2 text-sm text-gray-800";
