"use client";

import { useState } from "react";
import type { Citation } from "@/lib/types";

// Shows the policy chunks an AI decision cites, with the exact quote, so a reviewer can verify the source.
export function Citations({ citations }: { citations: Citation[] }) {
  const [open, setOpen] = useState(false);
  if (!citations.length) return <span className="text-xs text-gray-400">no policy citation</span>;
  return (
    <div className="mt-1">
      <button onClick={() => setOpen(!open)} className="text-xs text-indigo-600 hover:underline">
        {open ? "Hide" : "Show"} {citations.length} source{citations.length > 1 ? "s" : ""}
      </button>
      {open && (
        <ul className="mt-1 space-y-1">
          {citations.map((c) => (
            <li key={c.chunk_id} className="rounded border-l-2 border-indigo-300 bg-indigo-50/50 px-2 py-1 text-xs">
              <div className="font-medium text-gray-700">{c.title}</div>
              <div className="italic text-gray-600">“{c.quote}”</div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function MessageRefs({ ids, onFocus }: { ids: string[]; onFocus: (ids: string[]) => void }) {
  if (!ids.length) return null;
  return (
    <button onClick={() => onFocus(ids)} className="text-xs text-gray-500 hover:text-indigo-600 hover:underline">
      {ids.length} message{ids.length > 1 ? "s" : ""} ↗
    </button>
  );
}
