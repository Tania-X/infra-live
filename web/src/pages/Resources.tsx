import { useEffect, useState } from "react";
import { api, type TargetDetail } from "../api";
import { AuditList, ChangeList, RiskPanel, RuleTable } from "../components";
import { SOURCE } from "../status";

/** 快照超过这个分钟数就提示可能过期；只提示，不自动刷新。 */
const STALE_MINUTES = 10;

export function ResourcesPage({ target }: { target: string }) {
  const [detail, setDetail] = useState<TargetDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [liveError, setLiveError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingLive, setLoadingLive] = useState(false);

  function load(live = false) {
    if (live) {
      setLoadingLive(true);
      setLiveError(null);
    } else {
      setLoading(true);
      setError(null);
    }
    api
      .target(target, live)
      .then((next) => {
        setDetail(next);
        if (live) setLiveError(null);
      })
      .catch((err: Error) => {
        // 实时读取失败时保留旧数据，页面不整体切到错误态
        if (live && detail) {
          setLiveError(err.message);
        } else {
          setError(err.message);
        }
      })
      .finally(() => {
        setLoading(false);
        setLoadingLive(false);
      });
  }

  useEffect(() => {
    if (!target) return;
    setDetail(null);
    setLiveError(null);
    load();
  }, [target]);

  if (error) return <div className="error">{error}</div>;
  if (!target) {
    return (
      <p className="muted">
        还没有配置目标：在 <code>envs/&lt;provider&gt;/&lt;region&gt;/&lt;name&gt;.yaml</code>{" "}
        放一份期望状态。
      </p>
    );
  }
  if (!detail) return <p className="muted">读取中…</p>;

  const pending = detail.changes.length;
  const snapshotAt = detail.snapshot_at ? new Date(detail.snapshot_at) : null;
  const ageMin = snapshotAt
    ? Math.max(0, Math.floor((Date.now() - snapshotAt.getTime()) / 60000))
    : null;
  const stale = detail.source === "snapshot" && ageMin !== null && ageMin >= STALE_MINUTES;

  return (
    <div className="stack">
      {/* 面板一：只回答"云上现在是什么" */}
      <section className="section">
        <div className="row">
          <h2>云端现状</h2>
          <span className={`chip ${SOURCE[detail.source].chip}`}>{SOURCE[detail.source].label}</span>
          {ageMin !== null && (
            <span className="muted small">{ageMin < 1 ? "刚刚" : `${ageMin} 分钟前`}</span>
          )}
          {stale && <span className="chip chip-warn">可能过期</span>}
          <span className="muted small">{detail.target}</span>
          <button className="ghost" onClick={() => load(true)} disabled={loadingLive}>
            {loadingLive ? "读取中…" : "刷新（实时）"}
          </button>
        </div>

        {liveError && (
          <p className="error-inline">
            实时读取失败：{liveError}。下面显示的是
            {ageMin !== null ? `${ageMin} 分钟前` : "上一次"}的快照，可能不是最新。
          </p>
        )}
        {stale && !liveError && (
          <p className="muted small">
            快照已经 {ageMin} 分钟，数据可能过期；点「刷新（实时）」直接读云端。
          </p>
        )}
        <p className="muted small">
          只读。下面的风险来自巡检——它判的是"现状本身安不安全"。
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
          <span
            className={`chip ${
              liveError ? "chip-neutral" : pending ? "chip-warn" : "chip-ok"
            }`}
          >
            {liveError
              ? "未知（实时读取失败）"
              : pending
                ? `${pending} 处待同步`
                : "已一致"}
          </span>
        </div>
        <p className="muted small">
          {liveError
            ? "实时读取失败，下面的比对基于旧快照，不能当作当前结论。"
            : "两边不一致 = 还没收敛，不是故障。真实链路：merge 之后由私有部署仓的 CI 执行 apply，把云端拉回 Git 的状态。这里的比对基于当前快照。"}
        </p>

        <h3>这次差异的风险</h3>
        {liveError ? (
          <p className="muted">实时读取失败，无法确认当前差异。</p>
        ) : pending === 0 ? (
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
