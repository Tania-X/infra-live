import { useEffect, useRef, useState } from "react";
import { api, type Msg, type Proposal } from "../api";
import { ProposalCard } from "../components";

interface Bubble {
  role: "user" | "assistant";
  content: string;
  toolCalls?: string[];
  proposal?: Proposal | null;
  traceUrl?: string | null;
}

export function ChatPage({ target }: { target: string }) {
  const [messages, setMessages] = useState<Bubble[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [openPr, setOpenPr] = useState(false);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setMessages([]);
  }, [target]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, busy]);

  async function send() {
    const text = input.trim();
    if (!text || busy) return;

    const history: Msg[] = messages.map((m) => ({ role: m.role, content: m.content }));
    history.push({ role: "user", content: text });
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    setInput("");
    setBusy(true);

    try {
      const result = await api.chat(target, history, openPr);
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: result.reply,
          toolCalls: result.tool_calls,
          proposal: result.proposal,
          traceUrl: result.trace_url,
        },
      ]);
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: `出错了：${(err as Error).message}` },
      ]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="chat">
      <div className="messages">
        {messages.length === 0 && (
          <p className="muted">
            问它现状（「这个组现在有什么风险？」），或者让它改（「把 443 收窄到公司网段」）。
            它只能提议，不会执行。
          </p>
        )}

        {messages.map((message, index) => (
          <div key={index} className={`bubble ${message.role}`}>
            {message.toolCalls && message.toolCalls.length > 0 && (
              <div className="tools">
                {message.toolCalls.map((tool, i) => (
                  <span key={i} className="tag">
                    {tool}
                  </span>
                ))}
              </div>
            )}
            <div className="text">{message.content}</div>
            {message.proposal && <ProposalCard proposal={message.proposal} />}
            {message.traceUrl && (
              <a className="pr trace" href={message.traceUrl} target="_blank" rel="noreferrer">
                在 Langfuse 里看这次调用 ↗
              </a>
            )}
          </div>
        ))}

        {busy && <p className="muted">思考中…</p>}
        <div ref={bottom} />
      </div>

      <div className="composer">
        <label className="toggle" title="提案会先给你看；PR 才是正式提交，merge 仍由你在 GitHub 决定">
          <input
            type="checkbox"
            checked={openPr}
            onChange={(event) => setOpenPr(event.target.checked)}
          />
          出提案后直接开 PR
        </label>
        <textarea
          value={input}
          placeholder="一句话描述你想改什么，或问现状"
          onChange={(event) => setInput(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void send();
            }
          }}
        />
        <button onClick={() => void send()} disabled={busy || !input.trim()}>
          发送
        </button>
      </div>
    </div>
  );
}
