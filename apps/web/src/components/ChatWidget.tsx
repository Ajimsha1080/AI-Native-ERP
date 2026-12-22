"use client";

import { Icon } from "./Icon";

import { useState, useRef, useEffect } from "react";
import { apiClient, getCsrfToken } from "../lib/api-client";

interface ChatMsg {
  role: "user" | "assistant";
  content: string;
  branch?: string;
  intent_description?: string;
  citations?: Array<{
    source_index?: number;
    document_title: string;
    chunk_index?: number;
    department?: string;
    relevance_score?: number;
    excerpt?: string;
  }>;
}

export default function ChatWidget() {
  const [isOpen, setIsOpen] = useState(false);
  const [historyLoaded, setHistoryLoaded] = useState(false);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [messages, setMessages] = useState<ChatMsg[]>([
    {
      role: "assistant",
      content: "Hi! Ask me about inventory, sales orders, finances or your policy documents."
    }
  ]);
  const [playingIdx, setPlayingIdx] = useState<number | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  const playTTS = async (text: string, idx: number) => {
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current = null;
    }
    if (playingIdx === idx) {
      setPlayingIdx(null);
      return;
    }

    setPlayingIdx(idx);
    const cleanText = text.replace(/\[\^[0-9]+\]/g, "").slice(0, 400);
    try {
      const csrf = getCsrfToken();
      const res = await fetch("/api/v1/tts/speak", {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          ...(csrf ? { "X-CSRF-Token": csrf } : {}),
        },
        body: JSON.stringify({ text: cleanText }),
      });
      if (!res.ok) {
        setPlayingIdx(null);
        return;
      }
      const blob = await res.blob();
      const audioUrl = URL.createObjectURL(blob);
      const audio = new Audio(audioUrl);
      audioRef.current = audio;
      const cleanup = () => {
        URL.revokeObjectURL(audioUrl);
        setPlayingIdx(null);
      };
      audio.onended = cleanup;
      audio.onerror = cleanup;
      audio.play().catch(cleanup);
    } catch {
      setPlayingIdx(null);
    }
  };

  useEffect(() => {
    if (!isOpen || historyLoaded) return;
    let cancelled = false;
    setHistoryLoaded(true);
    apiClient
      .get("/api/v1/chat/history?session_id=global-copilot-widget")
      .then((res) => {
        if (cancelled) return;
        if (res?.messages && Array.isArray(res.messages) && res.messages.length > 0) {
          setMessages(res.messages);
        }
      })
      .catch((err: any) => {
        if (cancelled) return;
        setMessages((prev) => [
          ...prev,
          {
            role: "assistant",
            content: err?.message || "Failed to load chat history.",
            branch: "error",
          },
        ]);
      });
    return () => {
      cancelled = true;
    };
  }, [isOpen, historyLoaded]);

  useEffect(() => {
    if (isOpen) {
      messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages, isOpen]);

  const handleSend = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!input.trim() || loading) return;

    const userText = input.trim();
    setInput("");
    const newMsgs: ChatMsg[] = [...messages, { role: "user", content: userText }];
    setMessages(newMsgs);
    setLoading(true);

    try {
      const history = newMsgs.map((m) => ({ role: m.role, content: m.content }));
      const res = await apiClient.post("/api/v1/chat", {
        messages: history,
        session_id: "global-copilot-widget"
      });

      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: res.response || "Task processed.",
          branch: res.branch,
          intent_description: res.intent_description,
          citations: res.citations || []
        }
      ]);
    } catch (err: any) {
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: err?.message || "Failed to send message.",
          branch: "error"
        }
      ]);
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <button
        type="button"
        onClick={() => setIsOpen((prev) => !prev)}
        className="chat-launcher"
        aria-label={isOpen ? "Close assistant" : "Open assistant"}
        aria-expanded={isOpen}
        title="Ask the assistant"
      >
        <Icon name={isOpen ? "x" : "sparkles"} size={20} />
      </button>

      {isOpen && (
        <div className="chat-panel" role="dialog" aria-label="Assistant">
          <div className="chat-head">
            <span className="agent-avatar"><Icon name="sparkles" size={14} /></span>
            <div style={{ minWidth: 0 }}>
              <div className="chat-title">Assistant</div>
              <div className="chat-sub">Answers from your ERP data and knowledge base</div>
            </div>
            <button type="button" className="ds-btn ds-btn-ghost ds-btn-icon" style={{ marginLeft: "auto" }} onClick={() => setIsOpen(false)} aria-label="Close assistant">
              <Icon name="x" size={15} />
            </button>
          </div>

          <div className="chat-feed" aria-live="polite">
            {messages.map((m, idx) => (
              <div key={idx} className={`chat-msg ${m.role === "user" ? "user" : "assistant"}`}>
                <div className="chat-bubble">{m.content}</div>

                {(m.role === "assistant" || m.intent_description) && (
                  <div className="chat-meta">
                    {m.role === "assistant" && (
                      <button
                        type="button"
                        className="chat-meta-btn"
                        onClick={() => playTTS(m.content, idx)}
                        aria-pressed={playingIdx === idx}
                        title={playingIdx === idx ? "Stop audio" : "Listen"}
                      >
                        <Icon name={playingIdx === idx ? "stop" : "volume"} size={12} />
                        {playingIdx === idx ? "Stop" : "Listen"}
                      </button>
                    )}
                    {m.intent_description && <span>{m.intent_description}</span>}
                  </div>
                )}

                {m.citations && m.citations.length > 0 && (
                  <div className="chat-citations">
                    <div className="chat-citations-label">Sources</div>
                    {m.citations.slice(0, 2).map((c, cIdx) => (
                      <div key={cIdx} className="chat-citation">
                        <Icon name="file" size={12} />
                        <span>{c.document_title}</span>
                        <span className="text-faint">#{c.chunk_index || 0}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))}
            {loading && (
              <div className="thinking" style={{ fontSize: 12 }}>
                Thinking
                <span className="thinking-dots" aria-hidden="true"><i /><i /><i /></span>
              </div>
            )}
            <div ref={messagesEndRef} />
          </div>

          <form onSubmit={handleSend} className="chat-input-row">
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask about stock, orders, policies…"
              aria-label="Message the assistant"
              className="chat-input"
            />
            <button type="submit" className="icon-btn primary" disabled={loading || !input.trim()} aria-label="Send">
              <Icon name="arrowUp" size={15} strokeWidth={2.2} />
            </button>
          </form>
        </div>
      )}
    </>
  );
}
