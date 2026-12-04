// 类型从 openapi.json 生成，不要手写。
//   infra-live openapi > openapi.json
//   npm run gen:api
// 改 API 后没重新生成，CI 会把它打回。

import type { components } from "./generated/api";

type S = components["schemas"];

export type Level = S["RiskOut"]["level"];
export type Rule = S["RuleOut"];
export type Change =
  | S["AddChange"]
  | S["RemoveChange"]
  | S["ModifyChange"]
  | S["ReorderChange"];
export type Risk = S["RiskOut"];
export type AuditFinding = S["AuditFindingOut"];
export type TargetSummary = S["TargetSummary"];
export type TargetDetail = S["TargetDetail"];
export type Proposal = S["ProposalOut"];
export type ChatOut = S["ChatOut"];
export type Msg = S["ChatMessageIn"];
export type ReconcileEvent = S["ReconcileEvent"];
export type GovernanceTarget = S["GovernanceTarget"];
export type Governance = S["Governance"];
export type SpanOut = S["SpanOut"];
export type TraceSummary = S["TraceSummary"];
export type TraceDetail = S["TraceDetail"];
export type TicketStatus = S["TicketSummary"]["status"];
export type TicketSummary = S["TicketSummary"];

/** 契约里 investigation/result 是任意 JSON，前端这里给出已知形状，便于渲染。 */
export interface Investigation {
  at?: string;
  audit?: (string | { level: string; reason: string })[];
  drift?: Record<string, number>;
  risk?: string;
  observed?: number;
  desired?: number;
}

export interface ApplyResult {
  result?: string;
  applied?: number;
  error?: string;
  leftover?: number;
}

export type TicketDetail = Omit<S["TicketDetail"], "investigation" | "result"> & {
  investigation: Investigation | null;
  result: ApplyResult | null;
};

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
  tickets: (limit = 50) => request<TicketSummary[]>(`/proposals?limit=${limit}`),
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
