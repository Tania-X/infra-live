import { useEffect, useState } from "react";
import { api } from "../api";
import { SERVICE } from "../status";

export function AboutPage() {
  const [health, setHealth] = useState<string>("检查中…");

  useEffect(() => {
    api
      .health()
      .then((body) => setHealth(body.status))
      .catch((err: Error) => setHealth(`异常：${err.message}`));
  }, []);

  const service = health === "ok" ? SERVICE.ok : health.startsWith("异常") ? SERVICE.error : SERVICE.checking;

  return (
    <div className="stack">
      <section className="section">
        <h2>这是什么</h2>
        <p>
          用 Git 管理云资源的防火墙：AI 提议，人审批，CI 执行。回滚也是同一套路——再提一次反方向的变更。
        </p>
        <p className="muted">
          服务状态：
          <span className={`chip ${service.chip}`}>{service.label}</span>
        </p>
      </section>

    </div>
  );
}
