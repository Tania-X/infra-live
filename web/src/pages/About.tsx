import { useEffect, useState } from "react";
import { api } from "../api";

export function AboutPage() {
  const [health, setHealth] = useState<string>("检查中…");

  useEffect(() => {
    api
      .health()
      .then((body) => setHealth(body.status))
      .catch((err: Error) => setHealth(`异常：${err.message}`));
  }, []);

  return (
    <div className="stack">
      <section className="section">
        <h2>这是什么</h2>
        <p>
          用 Git 管理云资源的防火墙：AI 只提议，人审批，CI 执行。回滚也是同一套路——再提一次反方向的变更。
        </p>
        <p className="muted">服务状态：{health}</p>
      </section>

      <section className="section">
        <h2>红线</h2>
        <ul>
          <li>这个服务里没有 <code>apply</code>，也不应该有。</li>
          <li>模型只有两个工具：读现状、产提案。没有执行工具。</li>
          <li>执行权在 CI，只在 merge 之后，且只有那条路径持有写凭证。</li>
          <li>读不懂的规则一律报错，不猜、不兜底。</li>
        </ul>
      </section>
    </div>
  );
}
