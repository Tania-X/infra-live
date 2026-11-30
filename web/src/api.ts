// 和快照里的字段保持一致：snake_case，不在这里转驼峰，
// 免得「后端改字段名、前端悄悄变空」这种问题。

export type Level = "低" | "中" | "高" | "禁止合并";

export interface Rule {
  direction: string;
  protocol: string;
  ports: string;
  peer: string;
  action: string;
  note: string;
}

export type Change =
  | { kind: "add"; rule: Rule; position: number }
  | { kind: "remove"; rule: Rule; position: number }
  | { kind: "modify"; before: Rule; after: Rule }
  | { kind: "reorder"; before: Rule[]; after: Rule[] };

export interface Risk {
  level: Level;
  findings: string[];
}

export interface AuditFinding {
  level: Level;
  reason: string;
}

export interface TargetSummary {
  provider: string;
  region: string;
  name: string;
  path: string;
}

export interface TargetDetail {
  target: string;
  source: "snapshot" | "live";
  desired: Rule[];
  observed: Rule[];
  changes: Change[];
  risk: Risk;
  audit: AuditFinding[];
}

export interface Proposal {
  ticket_id?: string | null;
  noop?: boolean;
  intent: Record<string, unknown>;
  yaml: string;
  diff: string;
  changes: Change[];
  risk: Risk;
  pr?: string | null;
  pr_error?: string | null;
}

export interface ChatOut {
  reply: string;
  tool_calls: string[];
  proposal: Proposal | null;
  trace_id?: string | null;
  trace_url?: string | null;
}

export interface Msg {
  role: "user" | "assistant";
  content: string;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    headers: { "content-type": "application/json" },
    ...init,
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    // 后端所有错误都是 {error: {code, message, details}}
    const message = body?.error?.message ?? `HTTP ${response.status}`;
    throw new Error(message);
  }
  return body as T;
}

export const api = {
  health: () => request<{ status: string }>("/health"),
  governance: () => request<Governance>("/governance"),
  traces: (limit = 20) => request<TraceSummary[]>(`/traces?limit=${limit}`),
  tickets: () => request<TicketSummary[]>("/proposals"),
  ticket: (id: string) => request<TicketDetail>(`/proposals/${id}`),
  openPr: (id: string) => request<TicketDetail>(`/proposals/${id}/pr`, { method: "POST" }),
  syncTickets: () => request<TicketSummary[]>("/proposals/sync", { method: "POST" }),
  trace: (id: string) => request<TraceDetail>(`/traces/${id}`),
  targets: () => request<TargetSummary[]>("/targets"),
  target: (target: string, live = false) =>
    request<TargetDetail>(`/targets/${target}${live ? "?live=true" : ""}`),
  chat: (target: string, messages: Msg[], openPr = false) =>
    request<ChatOut>("/chat", {
      method: "POST",
      body: JSON.stringify({ target, messages, open_pr: openPr }),
    }),
};


export interface ReconcileEvent {
  at: string;
  target: string;
  spec?: string | null;
  policy?: string | null;
  decision: string;
  drift?: Record<string, number> | null;
  risk?: string | null;
  result?: string | null;
  applied?: number | null;
}

export interface GovernanceTarget {
  target: string;
  drift: Record<string, number>;
  risk: Level;
  converged: boolean;
  last: ReconcileEvent | null;
}

export interface Governance {
  targets: GovernanceTarget[];
  recent: ReconcileEvent[];
}


export interface SpanOut {
  id: number;
  name: string;
  type: string;
  model: string | null;
  input: unknown;
  output: unknown;
  usage: { input?: number; output?: number } | null;
  level: string | null;
  latency_ms: number;
  at: string;
}

export interface TraceSummary {
  id: string;
  at: string;
  target: string | null;
  input_preview: string | null;
  reply_preview: string | null;
  tools: string[];
  risk: string | null;
  has_proposal: boolean;
  latency_ms: number;
  error: string | null;
}

export interface TraceDetail extends TraceSummary {
  spans: SpanOut[];
}


export type TicketStatus = "draft" | "pr_open" | "merged" | "applied" | "closed";

export interface TicketSummary {
  id: string;
  noop: boolean;
  at: string;
  target: string | null;
  utterance: string | null;
  risk: string | null;
  status: TicketStatus;
  pr: string | null;
  trace_id: string | null;
}

export interface TicketDetail extends TicketSummary {
  intent: Record<string, unknown> | null;
  yaml: string | null;
  diff: string | null;
  changes: Change[];
  investigation: {
    at?: string;
    audit?: (string | { level: string; reason: string })[];
    drift?: Record<string, number>;
    risk?: string;
    observed?: number;
    desired?: number;
  } | null;
  result: { result?: string; applied?: number; error?: string; leftover?: number } | null;
  merged_sha: string | null;
  merged_by: string | null;
  merged_at: string | null;
}
