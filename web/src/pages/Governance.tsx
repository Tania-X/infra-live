import { useEffect, useState } from "react";
import { api, type Governance, type Level } from "../api";
import { Badge } from "../components";
import { formatTime } from "../time";

const DECISION_LABEL: Record<string, string> = {
  converged: "已收敛",
  report: "发现漂移（只报告）",
  heal: "自愈",
  "refuse-blocked": "拒绝自愈：禁止项",
  "refuse-unreadable": "拒绝：读取不完整",
  throttled: "超频，降级为报告",
  "refuse-live-heal": "拒绝：真实云端不支持写入",
};

function driftText(drift: Record<string, number>): string {
  const names: Record<string, string> = { add: "新增", remove: "删除", modify: "修改", reorder: "顺序" };
  const parts = Object.entries(drift)
    .filter(([, count]) => count > 0)
    .map(([kind, count]) => `${count} ${names[kind]}`);
  return parts.length ? parts.join(" / ") : "—";
}

export function GovernancePage() {
  const [data, setData] = useState<Governance | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .governance()
      .then(setData)
      .catch((err: Error) => setError(err.message));
  }, []);

  if (error) return <div className="error">{error}</div>;
  if (!data) return <p className="muted">读取中…</p>;

  const drifted = data.targets.filter((target) => !target.converged).length;
  const empty = data.targets.length === 0;

  return (
    <div className="stack">
      <section className="section">
        <div className="row">
          <h2>治理</h2>
          <span className="tag">{data.targets.length} 个目标</span>
          {!empty && (
            <span className={`chip ${drifted ? "chip-warn" : "chip-ok"}`}>
              {drifted ? `${drifted} 个有漂移` : "全部收敛"}
            </span>
          )}
        </div>
        <p className="muted small">
          漂移按当前的云端快照算；「上次对账」来自 reconcile 台账。服务只读，不会自动修。
        </p>

        {empty ? (
          <p className="muted">还没有配置目标。</p>
        ) : (
        <table>
          <thead>
            <tr>
              <th>目标</th>
              <th>漂移</th>
              <th>风险</th>
              <th>上次对账</th>
              <th>结果</th>
            </tr>
          </thead>
          <tbody>
            {data.targets.map((target) => (
              <tr key={target.target}>
                <td className="mono">{target.target}</td>
                <td>{target.converged ? <span className="chip chip-ok">一致</span> : driftText(target.drift)}</td>
                <td>
                  <Badge level={target.risk as Level} />
                </td>
                <td className="muted" title={target.last?.at ?? ""}>{target.last ? formatTime(target.last.at) : "从未"}</td>
                <td className="muted">
                  {target.last ? DECISION_LABEL[target.last.decision] ?? target.last.decision : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        )}
      </section>

      <section className="section">
        <h3>最近事件</h3>
        {data.recent.length === 0 ? (
          <p className="muted">台账还是空的。跑一次 <code>infra-live reconcile</code> 就会写进来。</p>
        ) : (
          <ul className="events">
            {data.recent.map((event, index) => (
              <li key={index}>
                <span className="muted mono" title={event.at}>{formatTime(event.at)}</span>
                <span className="mono">{event.target}</span>
                <span>{DECISION_LABEL[event.decision] ?? event.decision}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
