// Same-origin API client. Auth is the httpOnly cookie set by FastAPI; writes send the
// session-bound CSRF token (readable csrf_token cookie) in X-CSRF-Token.

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
  ) {
    super(message);
  }
}

function csrfToken(): string | undefined {
  if (typeof document === "undefined") return undefined;
  return document.cookie
    .split("; ")
    .find((c) => c.startsWith("csrf_token="))
    ?.split("=")[1];
}

let orgOverride: string | null = null;
export function setOrgOverride(orgId: string | null) {
  orgOverride = orgId;
  if (typeof window !== "undefined") {
    if (orgId) localStorage.setItem("qa_org", orgId);
    else localStorage.removeItem("qa_org");
  }
}
export function getOrgOverride(): string | null {
  if (orgOverride === null && typeof window !== "undefined") orgOverride = localStorage.getItem("qa_org");
  return orgOverride;
}

export async function api<T = unknown>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const method = (init.method || "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.json !== undefined) {
    headers.set("Content-Type", "application/json");
    init.body = JSON.stringify(init.json);
  }
  if (method !== "GET") {
    const t = csrfToken();
    if (t) headers.set("X-CSRF-Token", t);
  }
  const org = getOrgOverride();
  if (org) headers.set("X-Org-Id", org);
  const res = await fetch(path, { ...init, method, headers, credentials: "same-origin", cache: "no-store" });
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && typeof window !== "undefined" && !path.startsWith("/api/auth/")) {
      window.location.href = "/login";
    }
    const err = body?.error ?? {};
    throw new ApiError(res.status, err.code ?? "error", err.message ?? res.statusText, err.details);
  }
  return body as T;
}

export const fmt = {
  pct: (v: number | null | undefined) => (v === null || v === undefined ? "–" : `${Math.round(v * 100)}%`),
  usd: (v: number | null | undefined) => (v === null || v === undefined ? "–" : `$${v.toFixed(v < 0.01 ? 5 : 3)}`),
  num: (v: number | null | undefined, d = 1) => (v === null || v === undefined ? "–" : v.toFixed(d)),
  date: (v: string | null | undefined) => (v ? new Date(v).toLocaleString() : "–"),
};
