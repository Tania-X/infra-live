import { useEffect, useState } from "react";
import { api, type TicketDetail, type TicketStatus, type TicketSummary } from "../api";
import { Badge, ChangeList, DiffView } from "../components";
import { formatTime } from "../time";

const STATUS: Record<TicketStatus, string> = {
  draft: "草稿",
  pr_open: "等 review",
  merged: "已合并",
  applied: "已生效",
  closed: "已关闭",
};

const STATUS_CHIP: Record<TicketStatus, string> = {
  draft: "chip-neutral",
  pr_open: "chip-warn",
  merged: "chip-info",
  applied: "chip-ok",
  closed: "chip-neutral",
};

const RESULT_LABEL: Record<string, string> = {
  applied: "已生效",
  "already-converged": "已一致",
  "refused-unreadable": "被拒绝：读取不完整",
  "refused-blocked": "被拒绝：存在禁止项",
  "refused-reorder": "被拒绝：顺序变更",
  "write-failed": "写入失败",
  "not-converged": "写入后未收敛",
  "state-changed": "云端被改动，未执行",
};

function resultLabel(result: string | undefined) {
  return result ? (RESULT_LABEL[result] ?? result) : "已执行";
}

function time(at: string) {
  return formatTime(at);
}

export function ProposalsPage() {
  const [tickets, setTickets] = useState<TicketSummary[]>([]);
  const [detail, setDetail] = useState<TicketDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function refresh() {
    api
      .tickets()
      .then(setTickets)
      .catch((err: Error) => setError(err.message));
  }

  useEffect(refresh, []);

  async function openPr(id: string) {
    setBusy(true);
    try {
      setDetail(await api.openPr(id));
      refresh();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function sync() {
    setBusy(true);
    try {
      setTickets(await api.syncTickets());
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (error) return <div className="error">{error}</div>;

  const steps = detail
    ? [
        { label: "需求", done: true, meta: [time(detail.at)] },
        {
          label: "调查",
          done: !!detail.investigation,
          meta: detail.investigation
            ? [detail.investigation.at ? time(detail.investigation.at) : "已调查"]
            : ["未调查"],
        },
        {
          label: "方案",
          done: !!detail.pr || detail.noop,
          meta: [detail.pr ? "已开 PR" : detail.noop ? "无需变更" : "草稿"],
        },
        {
          label: "审批",
          done: !!detail.merged_by,
          meta: detail.merged_by
            ? [
                `${detail.merged_by} 合入`,
                detail.merged_sha ? `commit ${detail.merged_sha.slice(0, 7)}` : "",
                detail.merged_at ? time(detail.merged_at) : "",
              ].filter(Boolean)
            : ["未合并"],
        },
        {
          label: "结果",
          done: !!detail.result,
          meta: detail.result
            ? [
                resultLabel(detail.result.result),
                detail.result.applied ? `执行 ${detail.result.applied} 条` : "",
                detail.result.error ?? "",
              ].filter(Boolean)
            : ["未执行"],
        },
      ]
    : [];

  return (
    <div className="stack">
      <section className="section">
        <div className="row">
          <h2>提案</h2>
          <span className="tag">{tickets.length} 张 ticket</span>
          <button className="ghost" onClick={() => void sync()} disabled={busy}>
            同步 PR 状态
          </button>
        </div>
        <p className="muted small">
          每次变更一张 ticket，对应一个 Git PR。id 形如 <code>p-20261129-001</code>，分支就是{" "}
          <code>proposal/&lt;id&gt;</code>。
        </p>

        {tickets.length === 0 ? (
          <p className="muted">还没有提案。去「对话」页说一句。</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>ticket</th>
                <th>时间</th>
                <th>原话</th>
                <th>风险</th>
                <th>状态</th>
                <th>PR</th>
              </tr>
            </thead>
            <tbody>
              {tickets.map((ticket) => (
                <tr
                  key={ticket.id}
                  className="clickable"
                  onClick={() => {
                    if (detail?.id === ticket.id) {
                      setDetail(null);
                      return;
                    }
                    void api.ticket(ticket.id).then(setDetail);
                  }}
                >
                  <td className="mono">{ticket.id}</td>
                  <td className="muted mono" title={ticket.at}>{time(ticket.at)}</td>
                  <td className="muted">{ticket.utterance ?? "—"}</td>
                  <td>{ticket.risk ? <Badge level={ticket.risk as never} /> : "—"}</td>
                  <td>
                    <span className={`chip ${STATUS_CHIP[ticket.status]}`}>{STATUS[ticket.status]}</span>
                    {ticket.noop && <span className="tag" style={{ marginLeft: 6 }}>无变更</span>}
                  </td>
                  <td>
                    {ticket.pr ? (
                      <a className="pr" href={ticket.pr} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>
                        链接 ↗
                      </a>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {detail && (
        <section className="section ticket">
          <div className="row">
            <h3 style={{ margin: 0 }}>{detail.id}</h3>
            <span className={`chip ${STATUS_CHIP[detail.status]}`}>{STATUS[detail.status]}</span>
            {detail.risk && <Badge level={detail.risk as never} />}
            {detail.status === "draft" && !detail.noop && (
              <button onClick={() => void openPr(detail.id)} disabled={busy}>开 PR</button>
            )}
            {detail.pr && (
              <a className="pr" href={detail.pr} target="_blank" rel="noreferrer">在 GitHub 查看</a>
            )}
          </div>

          <div className="ticket-body">
            <ol className="timeline">
              {steps.map((step) => (
                <li key={step.label} className={step.done ? "done" : ""}>
                  <span className="dot" />
                  <div className="stage">{step.label}</div>
                  {step.meta.map((line) => (
                    <div className="meta" key={line}>{line}</div>
                  ))}
                </li>
              ))}
            </ol>

            <div className="ticket-main">
              <p className="utterance">{detail.utterance}</p>

              {detail.investigation && detail.investigation.audit !== undefined && (
                <>
                  <h4>调查记录</h4>
                  <p className="muted small">
                    模型下判断前看到的：现状 {detail.investigation.observed ?? "?"} 条规则、期望{" "}
                    {detail.investigation.desired ?? "?"} 条。
                  </p>
                  <ul className="changes">
                    {(detail.investigation.audit ?? []).map((item, index) =>
                      typeof item === "string" ? (
                        <li key={index}>{item}</li>
                      ) : (
                        <li key={index}>
                          <Badge level={item.level as never} /> {item.reason}
                        </li>
                      ),
                    )}
                    {(detail.investigation.audit ?? []).length === 0 && (
                      <li className="muted">巡检没有发现问题</li>
                    )}
                  </ul>
                </>
              )}

              {detail.noop ? (
                <p className="muted">
                  这份提案和 Git 里现有内容一致，<strong>不会产生文件变更</strong>。
                </p>
              ) : (
                detail.diff && (
                  <>
                    <h4>这个 PR 会改什么</h4>
                    <DiffView diff={detail.diff} />
                  </>
                )
              )}

              {detail.changes.length > 0 && (
                <>
                  <h4>
                    {detail.noop
                      ? "云端还差什么（这份提案不改文件，所以不会影响它们）"
                      : "云端还差什么（merge 后 apply 会一起拉齐）"}
                  </h4>
                  <ChangeList changes={detail.changes} />
                </>
              )}

              <details>
                <summary>意图与 YAML</summary>
                <pre>{JSON.stringify(detail.intent, null, 2)}</pre>
                <pre>{detail.yaml}</pre>
              </details>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
