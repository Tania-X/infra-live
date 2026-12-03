import { useEffect, useState } from "react";
import { api, type SpanOut, type TraceDetail, type TraceSummary } from "../api";
import { Badge } from "../components";
import { TRACE_RESULT } from "../status";
import { formatTime } from "../time";

interface Phase {
  name: string;
  spans: SpanOut[];
  total: number;
}

/** 每个 generation 归属于它接下来调用的工具；没有后续工具就是最终回答。 */
function groupPhases(spans: SpanOut[]): Phase[] {
  const phases: Phase[] = [];
  const byName = new Map<string, Phase>();

  const push = (name: string, span: SpanOut) => {
    let phase = byName.get(name);
    if (!phase) {
      phase = { name, spans: [], total: 0 };
      byName.set(name, phase);
      phases.push(phase);
    }
    phase.spans.push(span);
    phase.total += span.latency_ms;
  };

  const phaseOfTool = (name: string) =>
    name.includes("describe") ? "调查" : name.includes("propose") ? "提案" : "工具";

  spans.forEach((span, index) => {
    if (span.type === "tool") {
      push(phaseOfTool(span.name), span);
      return;
    }
    const nextTool = spans.slice(index + 1).find((item) => item.type === "tool");
    push(nextTool ? phaseOfTool(nextTool.name) : "回答", span);
  });

  return phases;
}

function SpanBar({ span, max }: { span: SpanOut; max: number }) {
  const width = max > 0 ? Math.max(1, (span.latency_ms / max) * 100) : 1;
  const cls = span.level === "ERROR" ? "bar-err" : span.type === "generation" ? "bar-model" : "bar-tool";
  return (
    <span className="bar" title={`${span.latency_ms}ms`}>
      <i className={cls} style={{ width: `${width}%` }} />
    </span>
  );
}

export function ObservabilityPage() {
  const [traces, setTraces] = useState<TraceSummary[]>([]);
  const [detail, setDetail] = useState<TraceDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [limit, setLimit] = useState(50);

  useEffect(() => {
    api
      .traces(limit)
      .then(setTraces)
      .catch((err: Error) => setError(err.message));
  }, [limit]);

  if (error) return <div className="error">{error}</div>;

  const max = detail ? Math.max(...detail.spans.map((span) => span.latency_ms), 1) : 1;

  return (
    <div className="stack">
      <section className="section">
        <div className="row">
          <h2>观测</h2>
          <span className="tag">{traces.length} 条 trace</span>
          <label className="muted small">
            显示最近{" "}
            <select value={limit} onChange={(event) => setLimit(Number(event.target.value))}>
              <option value={20}>20</option>
              <option value={50}>50</option>
              <option value={100}>100</option>
            </select>{" "}
            条
          </label>
        </div>
        <p className="muted small">
          每次对话一条 trace，落在本机 SQLite，不发给第三方。点一行展开阶段和耗时。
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
                  <td className="muted mono" title={trace.at}>{formatTime(trace.at)}</td>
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
            <span className="chip chip-neutral">{detail.latency_ms}ms</span>
          </div>
          <p className="muted">{detail.input_preview}</p>
          {detail.error && <p className="err">{detail.error}</p>}

          {detail.spans.length === 0 ? (
            <p className="muted">这条 trace 没有记录到 span。</p>
          ) : (
            groupPhases(detail.spans).map((phase) => (
              <div className="phase" key={phase.name}>
                <div className="phase-head">
                  <strong>{phase.name}</strong>
                  <span className="muted small">{phase.total}ms</span>
                </div>
                {phase.spans.map((span) => (
                  <div className="span" key={span.id}>
                    <div className="span-line">
                      <span className="tag">{span.type}</span>
                      <span className="mono span-name">{span.name}</span>
                      <SpanBar span={span} max={max} />
                      <span className="muted small">{span.latency_ms}ms</span>
                      {span.model && <span className="muted small">{span.model}</span>}
                      {span.usage && (
                        <span className="muted small">
                          in {span.usage.input ?? 0} / out {span.usage.output ?? 0}
                        </span>
                      )}
                    </div>
                    <details>
                      <summary>输入 / 输出</summary>
                      <pre>{JSON.stringify({ input: span.input, output: span.output }, null, 2)}</pre>
                    </details>
                  </div>
                ))}
              </div>
            ))
          )}
        </section>
      )}
    </div>
  );
}
