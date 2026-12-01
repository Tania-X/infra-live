import { useEffect, useState } from "react";
import { api, type TargetDetail } from "../api";
import { AuditList, ChangeList, RiskPanel, RuleTable } from "../components";

export function ResourcesPage({ target }: { target: string }) {
  const [detail, setDetail] = useState<TargetDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  function load(live = false) {
    setLoading(true);
    setError(null);
    api
      .target(target, live)
      .then(setDetail)
      .catch((err: Error) => setError(err.message))
      .finally(() => setLoading(false));
  }

  useEffect(() => {
    if (!target) return;
    setDetail(null);
    load();
  }, [target]);

  if (error) return <div className="error">{error}</div>;
  if (!detail) return <p className="muted">读取中…</p>;

  const pending = detail.changes.length;

  return (
    <div className="stack">
      {/* 面板一：只回答"云上现在是什么" */}
      <section className="section">
        <div className="row">
          <h2>云端现状</h2>
          <span className={`chip ${detail.source === "live" ? "chip-ok" : "chip-neutral"}`}>
            {detail.source === "live" ? "实时" : "快照"}
          </span>
          <span className="muted small">{detail.target}</span>
          <button className="ghost" onClick={() => load(true)} disabled={loading}>
            {loading ? "读取中…" : "刷新（实时）"}
          </button>
        </div>
        <p className="muted small">
          只读。下面的风险来自巡检——它判的是"现状本身安不安全"。快照可能不是最新的，
          要点「刷新（实时）」才会直接读云端。
        </p>

        <h3>现状风险</h3>
        <AuditList findings={detail.audit} />

        <h3>规则</h3>
        <RuleTable rules={detail.observed} />
      </section>

      {/* 面板二：只回答"Git 想要什么、差在哪" */}
      <section className="section">
        <div className="row">
          <h2>Git 期望 vs 云端</h2>
          <span className={`chip ${pending ? "chip-warn" : "chip-ok"}`}>
            {pending ? `${pending} 处待同步` : "已一致"}
          </span>
        </div>
        <p className="muted small">
          两边不一致 = 还没收敛，不是故障。真实链路：merge 之后由私有部署仓的 CI 执行{" "}
          <code>apply</code>，把云端拉回 Git 的状态。这里的比对基于当前快照。
        </p>

        <h3>这次差异的风险</h3>
        {pending === 0 ? (
          <p className="muted">没有变更，不需要判定</p>
        ) : (
          <>
            <RiskPanel risk={detail.risk} />
            <ChangeList changes={detail.changes} />
          </>
        )}

        <h3>Git 里的期望</h3>
        <RuleTable rules={detail.desired} />
      </section>
    </div>
  );
}
