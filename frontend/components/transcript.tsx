"use client";

import clsx from "clsx";
import type { Message } from "@/lib/types";

export function Transcript({ messages, highlight = [] }: { messages: Message[]; highlight?: string[] }) {
  return (
    <ol className="space-y-2">
      {messages.map((m) => {
        const agent = m.speaker_role === "agent";
        const hit = highlight.includes(m.id);
        return (
          <li key={m.id} id={`msg-${m.id}`} className={clsx("flex", agent ? "justify-end" : "justify-start")}>
            <div
              className={clsx(
                "max-w-[80%] rounded-lg px-3 py-2 text-sm",
                agent ? "bg-indigo-50 text-gray-900" : m.speaker_role === "system" ? "bg-gray-100 text-gray-600" : "bg-white ring-1 ring-gray-200",
                hit && "ring-2 ring-amber-400",
              )}
            >
              <div className="mb-0.5 text-xs text-gray-500">
                {m.speaker_role}
                {m.speaker_name ? ` · ${m.speaker_name}` : ""}
                {m.ts ? ` · ${new Date(m.ts).toLocaleTimeString()}` : ""}
              </div>
              <div className="whitespace-pre-wrap">{m.text}</div>
            </div>
          </li>
        );
      })}
    </ol>
  );
}
