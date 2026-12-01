import { useEffect, useState } from "react";
import { api, type TraceDetail, type TraceSummary } from "../api";
import { Badge } from "../components";
import { TRACE_RESULT } from "../status";
import { formatTime } from "../time";

function time(at: string) {
  return formatTime(at);
}

export function ObservabilityPage() {
  const [traces, setTraces] = useState<TraceSummary[]>([]);
  const [detail, setDetail] = useState<TraceDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .traces()
      .then(setTraces)
      .catch((err: Error) => setError(err.message));
  }, []);

  if (error) return <div className="error">{error}</div>;

  return (
    <div className="stack">
      <section className="section">
        <div className="row">
          <h2>观测</h2>
          <span className="tag">{traces.length} 条 trace</span>
        </div>
        <p className="muted small">
          每次对话一条 trace，落在本机 SQLite，不发给第三方。点一行看 span 树。
        </p>

        {traces.length === 0 ? (
          <p className="muted">还没有记录。去「对话」页问一句。</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>时间</th>
                <th>目标</th>
                <th>工具</th>
                <th>耗时</th>
                <th>风险</th>
                <th>结果</th>
              </tr>
            </thead>
            <tbody>
              {traces.map((trace) => (
                <tr
                  key={trace.id}
                  className="clickable"
                  onClick={() => {
                    if (detail?.id === trace.id) {
                      setDetail(null);
                      return;
                    }
                    void api.trace(trace.id).then(setDetail);
                  }}
                >
                  <td className="muted mono">{time(trace.at)}</td>
                  <td className="mono">{trace.target ?? "—"}</td>
                  <td>{trace.tools.length ? trace.tools.join(" → ") : "—"}</td>
                  <td>{trace.latency_ms}ms</td>
                  <td>{trace.risk ? <Badge level={trace.risk as never} /> : "—"}</td>
                  <td>
                    {(() => {
                      const state = trace.error
                        ? TRACE_RESULT.error
                        : trace.has_proposal
                          ? TRACE_RESULT.proposal
                          : TRACE_RESULT.reply;
                      return <span className={`chip ${state.chip}`}>{state.label}</span>;
                    })()}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {detail && (
        <section className="section">
          <div className="row">
            <h3 style={{ margin: 0 }}>trace {detail.id}</h3>
            <span className="tag">{detail.latency_ms}ms</span>
          </div>
          <p className="muted">{detail.input_preview}</p>{detail.error && <p className="err">{detail.error}</p>}
          <ul className="spans">
            {detail.spans.map((span) => (
              <li key={span.id}>
                <span className="tag">{span.type}</span>
                <span className="mono">{span.name}</span>
                <span className="muted">{span.latency_ms}ms</span>
                {span.model && <span className="muted">{span.model}</span>}
                {span.usage && (
                  <span className="muted">
                    in {span.usage.input ?? 0} / out {span.usage.output ?? 0} tokens
                  </span>
                )}
                <details>
                  <summary>输入 / 输出</summary>
                  <pre>{JSON.stringify({ input: span.input, output: span.output }, null, 2)}</pre>
                </details>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
