// 状态 → 颜色/文案 的唯一映射。页面只查这里，不再各自写一套。
// 对应文档：docs/prd/states.md
import type { Level, TicketStatus } from "./api";

export type Chip = "chip-ok" | "chip-warn" | "chip-danger" | "chip-neutral" | "chip-info";

export const LEVEL_CHIP: Record<Level, Chip> = {
  低: "chip-ok",
  中: "chip-warn",
  高: "chip-danger",
  禁止合并: "chip-danger",
};

export const TICKET_STATUS: Record<TicketStatus, { label: string; chip: Chip }> = {
  draft: { label: "草稿", chip: "chip-neutral" },
  pr_open: { label: "等 review", chip: "chip-warn" },
  merged: { label: "已合并", chip: "chip-info" },
  applied: { label: "已生效", chip: "chip-ok" },
  closed: { label: "已关闭", chip: "chip-neutral" },
};

export const SOURCE: Record<"snapshot" | "live", { label: string; chip: Chip }> = {
  snapshot: { label: "快照", chip: "chip-neutral" },
  live: { label: "实时", chip: "chip-ok" },
};

export const TRACE_RESULT: Record<"error" | "proposal" | "reply", { label: string; chip: Chip }> = {
  error: { label: "失败", chip: "chip-danger" },
  proposal: { label: "有提案", chip: "chip-warn" },
  reply: { label: "仅回答", chip: "chip-neutral" },
};

export const SERVICE: Record<"ok" | "error" | "checking", { label: string; chip: Chip }> = {
  ok: { label: "正常", chip: "chip-ok" },
  error: { label: "异常", chip: "chip-danger" },
  checking: { label: "检查中", chip: "chip-neutral" },
};

const RESULT: Record<string, string> = {
  applied: "已生效",
  "already-converged": "已一致",
  "refused-unreadable": "被拒绝：读取不完整",
  "refused-blocked": "被拒绝：存在禁止项",
  "refused-reorder": "被拒绝：顺序变更",
  "write-failed": "写入失败",
  "not-converged": "写入后未收敛",
  "state-changed": "云端被改动，未执行",
};

export function resultLabel(result: string | undefined): string {
  return result ? (RESULT[result] ?? result) : "已执行";
}
