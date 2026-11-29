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

  return (
    <div className="stack">
      <section className="card">
        <div className="row">
          <h2>{detail.target}</h2>
          <span className="tag">{detail.source === "live" ? "实时" : "快照"}</span>
        </div>

        <div className="grid">
          <div>
            <h3>现状风险</h3>
            <AuditList findings={detail.audit} />
          </div>
          <div>
            <h3>这次差异的风险</h3>
            <RiskPanel risk={detail.risk} />
            <ChangeList changes={detail.changes} />
          </div>
        </div>
      </section>

      <section className="card">
        <h3>期望状态（Git 里写的）</h3>
        <RuleTable rules={detail.desired} />
      </section>

      <section className="card">
        <h3>云端现状</h3>
        <RuleTable rules={detail.observed} />
      </section>
    </div>
  );
}
