import { useEffect, useState } from "react";
import { api, type TargetDetail } from "../api";
import { AuditList, ChangeList, RiskPanel, RuleTable } from "../components";

export function ResourcesPage({ target }: { target: string }) {
  const [detail, setDetail] = useState<TargetDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!target) return;
    setDetail(null);
    setError(null);
    api
      .target(target)
      .then(setDetail)
      .catch((err: Error) => setError(err.message));
  }, [target]);

  if (error) return <div className="error">{error}</div>;
  if (!detail) return <p className="muted">读取中…</p>;

  const pending = detail.changes.length;

  return (
    <div className="stack">
      {/* 面板一：只回答"云上现在是什么" */}
      <section className="card">
        <div className="row">
          <h2>云端现状</h2>
          <span className="tag">{detail.source === "live" ? "实时" : "快照"}</span>
          <span className="muted small">{detail.target}</span>
        </div>
        <p className="muted small">只读。下面的风险来自巡检——它判的是"现状本身安不安全"。</p>

        <h3>现状风险</h3>
        <AuditList findings={detail.audit} />

        <h3>规则</h3>
        <RuleTable rules={detail.observed} />
      </section>

      {/* 面板二：只回答"Git 想要什么、差在哪" */}
      <section className="card">
        <div className="row">
          <h2>Git 期望 vs 云端</h2>
          <span className="tag beta">开发中 · 仅展示</span>
          <span className={pending ? "tag warn" : "tag"}>
            {pending ? `${pending} 处待同步` : "已一致"}
          </span>
        </div>
        <p className="muted small">
          两边不一致 = 还没收敛，不是故障。真实链路里由 <code>reconcile</code> /{" "}
          <code>apply</code> 拉回 Git 的状态；当前写路径只到假云端，所以这里会一直有差异。
        </p>

        <h3>这次差异的风险</h3>
        <RiskPanel risk={detail.risk} />
        <ChangeList changes={detail.changes} />

        <h3>Git 里的期望</h3>
        <RuleTable rules={detail.desired} />
      </section>
    </div>
  );
}
