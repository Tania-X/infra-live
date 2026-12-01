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
          用 Git 管理云资源的防火墙：AI 提议，人审批，CI 执行。回滚也是同一套路——再提一次反方向的变更。
        </p>
        <p className="muted">
          服务状态：
          <span
            className={`chip ${
              health === "ok" ? "chip-ok" : health.startsWith("异常") ? "chip-danger" : "chip-neutral"
            }`}
          >
            {health === "ok" ? "正常" : health.startsWith("异常") ? "异常" : "检查中"}
          </span>
        </p>
      </section>

    </div>
  );
}
