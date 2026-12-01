import { useState } from "react";
import type { AuditFinding, Change, Level, Proposal, Risk, Rule } from "./api";

const LEVEL_CLASS: Record<Level, string> = {
  低: "chip-ok",
  中: "chip-warn",
  高: "chip-danger",
  禁止合并: "chip-danger solid",
};

export function Badge({ level }: { level: Level }) {
  return <span className={`chip ${LEVEL_CLASS[level]}`}>{level}</span>;
}

const SYMBOL: Record<Change["kind"], string> = {
  add: "+",
  remove: "−",
  modify: "~",
  reorder: "↕",
};

function peerLabel(rule: Rule) {
  return rule.direction === "egress" ? "目的" : "来源";
}

export function ChangeList({ changes }: { changes: Change[] }) {
  if (changes.length === 0) return <p className="muted">无变更</p>;

  return (
    <ul className="changes">
      {changes.map((change, index) => {
        if (change.kind === "reorder") {
          return (
            <li key={index}>
              <span className="op reorder">顺序</span>
              规则的先后顺序变了
            </li>
          );
        }

        if (change.kind === "add") {
          const rule = change.rule;
          return (
            <li key={index}>
              <span className="op add">新增</span>
              {rule.protocol} <code>{rule.ports}</code>：{peerLabel(rule)}{" "}
              <code>{rule.peer}</code>，动作 {rule.action}
            </li>
          );
        }

        if (change.kind === "remove") {
          const rule = change.rule;
          return (
            <li key={index}>
              <span className="op remove">删除</span>
              {rule.protocol} <code>{rule.ports}</code>：{peerLabel(rule)}{" "}
              <code>{rule.peer}</code>，动作 {rule.action}
            </li>
          );
        }

        const parts: string[] = [];
        if (change.before.peer !== change.after.peer) {
          parts.push(`对端从 ${change.before.peer} 改为 ${change.after.peer}`);
        }
        if (change.before.action !== change.after.action) {
          parts.push(`动作从 ${change.before.action} 改为 ${change.after.action}`);
        }
        return (
          <li key={index}>
            <span className="op modify">修改</span>
            {change.after.protocol} <code>{change.after.ports}</code>：{parts.join("；")}
          </li>
        );
      })}
    </ul>
  );
}

export function AuditList({ findings }: { findings: AuditFinding[] }) {
  if (findings.length === 0) return <p className="muted">没有发现问题</p>;
  return (
    <ul className="audit">
      {findings.map((finding, index) => (
        <li key={index}>
          <Badge level={finding.level} />
          <span>{finding.reason}</span>
        </li>
      ))}
    </ul>
  );
}

export function RiskPanel({ risk }: { risk: Risk }) {
  return (
    <div className="row">
      <Badge level={risk.level} />
      <span className="muted">
        {risk.findings.length === 0 ? "无判定" : risk.findings.join("；")}
      </span>
    </div>
  );
}

export function RuleTable({ rules }: { rules: Rule[] }) {
  if (rules.length === 0) return <p className="muted">（空）</p>;
  return (
    <table>
      <thead>
        <tr>
          <th>方向</th>
          <th>协议</th>
          <th>端口</th>
          <th>对端</th>
          <th>动作</th>
          <th>备注</th>
        </tr>
      </thead>
      <tbody>
        {rules.map((rule, index) => (
          <tr key={index}>
            <td>{rule.direction}</td>
            <td>{rule.protocol}</td>
            <td className="mono">{rule.ports}</td>
            <td className="mono">{rule.peer}</td>
            <td>{rule.action}</td>
            <td className="muted">{rule.note}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function diffClass(line: string): string {
  if (line.startsWith("+++") || line.startsWith("---")) return "diff-head";
  if (line.startsWith("@@")) return "diff-hunk";
  if (line.startsWith("+")) return "diff-add";
  if (line.startsWith("-")) return "diff-del";
  return "diff-ctx";
}

export function DiffView({ diff }: { diff: string }) {
  if (!diff) return <p className="muted">没有差异</p>;
  return (
    <pre className="diff">
      {diff.split("\n").map((line, index) => (
        <div key={index} className={diffClass(line)}>
          {line || " "}
        </div>
      ))}
    </pre>
  );
}

export function ProposalCard({ proposal }: { proposal: Proposal }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    await navigator.clipboard.writeText(proposal.yaml);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }

  return (
    <div className="proposal">
      <div className="row">
        <strong>提案</strong>
        {proposal.ticket_id && <span className="tag mono">{proposal.ticket_id}</span>}
        <Badge level={proposal.risk.level} />
        <span className="muted">未执行 · 要人来开 PR 并 merge</span>
      </div>
      {proposal.noop && (
        <p className="muted">
          这份提案和 Git 里现有内容一致，<strong>不会改变任何文件</strong>——想改的东西已经是这个状态。
        </p>
      )}

      <h4>云端还差什么（merge 后 apply 会一起拉齐）</h4>
      <ChangeList changes={proposal.changes} />

      {!proposal.noop && proposal.diff && (
        <>
          <h4>这个提案会改什么（文件差异）</h4>
          <DiffView diff={proposal.diff} />
        </>
      )}

      <details>
        <summary>要写入的完整 YAML</summary>
        <pre>{proposal.yaml}</pre>
      </details>

      <div className="row">
        <button className="ghost" onClick={copy}>
          {copied ? "已复制" : "复制 YAML"}
        </button>
        {proposal.pr && (
          <a className="pr" href={proposal.pr} target="_blank" rel="noreferrer">
            已开 PR ↗
          </a>
        )}
        {proposal.pr_error && <span className="error-inline">开 PR 失败：{proposal.pr_error}</span>}
      </div>
    </div>
  );
}
