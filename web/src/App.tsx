import { useEffect, useState } from "react";
import { api, type TargetSummary } from "./api";
import { AboutPage } from "./pages/About";
import { ChatPage } from "./pages/Chat";
import { GovernancePage } from "./pages/Governance";
import { ObservabilityPage } from "./pages/Observability";
import { ProposalsPage } from "./pages/Proposals";
import { ResourcesPage } from "./pages/Resources";

type Tab = "resources" | "governance" | "chat" | "proposals" | "observability" | "about";

const TABS: { key: Tab; label: string }[] = [
  { key: "chat", label: "对话" },
  { key: "resources", label: "资源" },
  { key: "governance", label: "治理" },
  { key: "proposals", label: "提案" },
  { key: "observability", label: "观测" },
  { key: "about", label: "关于" },
];

function readTab(): Tab {
  const tab = location.hash.slice(1);
  return TABS.some((item) => item.key === tab) ? (tab as Tab) : "chat";
}

export function App() {
  const [targets, setTargets] = useState<TargetSummary[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [target, setTarget] = useState<string>("");
  const [tab, setTab] = useState<Tab>(() => readTab());
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const onHash = () => setTab(readTab());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    api
      .targets()
      .then((list) => {
        setTargets(list);
        if (list[0]) {
          setTarget(`${list[0].provider}/${list[0].region}/${list[0].name}`);
        }
        setLoaded(true);
      })
      .catch((err: Error) => setError(err.message));
  }, []);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          infra-live
          <span className="muted small">AI 提议 · Git 审批 · CI 执行</span>
        </div>

        <nav className="tabs">
          {TABS.map((item) => (
            <button
              key={item.key}
              className={tab === item.key ? "tab active" : "tab"}
              onClick={() => {
                setTab(item.key);
                location.hash = item.key;
              }}
            >
              {item.label}
            </button>
          ))}
        </nav>

        <select value={target} onChange={(event) => setTarget(event.target.value)}>
          {targets.map((item) => (
            <option key={item.path} value={`${item.provider}/${item.region}/${item.name}`}>
              {item.provider} / {item.region} / {item.name}
            </option>
          ))}
        </select>
      </header>

      {error && <div className="error">连不上服务：{error}</div>}

      <main>
        {tab === "resources" && <ResourcesPage target={target} />}
        {tab === "governance" && <GovernancePage />}
        {tab === "chat" && <ChatPage target={target} />}
        {tab === "proposals" && <ProposalsPage />}
        {tab === "observability" && <ObservabilityPage />}
        {tab === "about" && <AboutPage />}
      </main>
    </div>
  );
}
