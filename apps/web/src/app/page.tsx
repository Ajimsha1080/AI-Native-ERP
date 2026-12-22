"use client";

import { useState, useEffect, useRef, Suspense } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { apiClient, getCsrfToken } from "@/lib/api-client";
import { AmbientVoiceStudio } from "@/components/AmbientVoiceStudio";
import { ErrorState } from "@/components/ErrorState";
import { Icon } from "@/components/Icon";

const FOCUS_AREAS = ["Auto", "Finance", "Inventory", "Procurement", "Sales", "Operations", "HR", "Analytics", "Compliance"];

interface Conversation {
  session_id: string;
  title: string;
  updated_at: string | null;
  turns: number;
}

const newSessionId = () =>
  typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `s-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;

function timeAgo(iso: string | null) {
  if (!iso) return "";
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (minutes < 1) return "Just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return new Date(iso).toLocaleDateString();
}

function AICommandCenterContent() {
  const searchParams = useSearchParams();
  const contextParam = searchParams.get("context");

  const [query, setQuery] = useState("");
  const [messages, setMessages] = useState<any[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const [homeData, setHomeData] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const matchFocus = (value: string | null) => FOCUS_AREAS.find((a) => a.toLowerCase() === (value || "").toLowerCase()) || "Auto";
  const [contextAgent, setContextAgent] = useState(matchFocus(contextParam));
  // One id per conversation: the server keeps its turns, so follow-up questions have context
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [conversations, setConversations] = useState<Conversation[] | null>(null);
  const [conversationsError, setConversationsError] = useState(false);
  const [openingSession, setOpeningSession] = useState<string | null>(null);
  const [isVoiceStudioOpen, setIsVoiceStudioOpen] = useState(false);
  const [showLeftDrawer, setShowLeftDrawer] = useState(false);
  const [showRightDrawer, setShowRightDrawer] = useState(false);
  const [playingIdx, setPlayingIdx] = useState<number | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const qParam = searchParams.get("query");
    if (qParam) {
      setQuery(qParam);
    }
  }, [searchParams]);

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
    const cleanText = text.replace(/\[\^[0-9]+\]/g, "").slice(0, 500);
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
    if (contextParam) {
      setContextAgent(matchFocus(contextParam));
      setQuery(`Analyze ${contextParam} data`);
    }
  }, [contextParam]);

  useEffect(() => {
    let isMounted = true;
    apiClient.get("/api/v1/dashboard/home")
      .then(data => {
        if (isMounted && data) {
          setHomeData(data);
          setError(null);
        }
      })
      .catch((err) => {
        if (isMounted) {
          setError(err?.message || "Failed to load live dashboard metrics.");
          setHomeData(null);
        }
      });
    return () => { isMounted = false; };
  }, []);

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  };

  useEffect(() => {
    scrollToBottom();
  }, [messages, isSearching]);

  const loadConversations = async () => {
    try {
      const data = await apiClient.get("/api/v1/dashboard/conversations?limit=20");
      setConversations(Array.isArray(data?.conversations) ? data.conversations : []);
      setConversationsError(false);
    } catch {
      setConversationsError(true);
    }
  };

  useEffect(() => {
    loadConversations();
  }, []);

  const handleSearch = async (e?: React.FormEvent, presetQuery?: string) => {
    if (e) e.preventDefault();
    const q = presetQuery || query;
    if (!q.trim() || isSearching || openingSession) return;

    const session = sessionId || newSessionId();
    if (!sessionId) setSessionId(session);
    setMessages((prev) => [...prev, { role: "user", content: q }]);
    setQuery("");
    setIsSearching(true);

    try {
      const data = await apiClient.post("/api/v1/dashboard/command", {
        query: q,
        session_id: session,
        ...(contextAgent !== "Auto" ? { focus: contextAgent } : {}),
      });
      setMessages((prev) => [...prev, { role: "ai", data }]);
      loadConversations();
    } catch (err) {
      const detail = err instanceof Error && err.message ? err.message : "";
      setMessages((prev) => [
        ...prev,
        { role: "ai", error: `${detail || "The AI request failed."} Your ERP data is unchanged.` },
      ]);
    } finally {
      setIsSearching(false);
    }
  };

  const startNewConversation = () => {
    setMessages([]);
    setQuery("");
    setSessionId(null);
    setShowLeftDrawer(false);
  };

  const openConversation = async (id: string) => {
    if (id === sessionId) {
      setShowLeftDrawer(false);
      return;
    }
    setOpeningSession(id);
    try {
      const data = await apiClient.get(`/api/v1/dashboard/conversations/${encodeURIComponent(id)}`);
      const restored = (Array.isArray(data?.messages) ? data.messages : []).map((m: { role: string; content: string }) =>
        m.role === "user"
          ? { role: "user", content: m.content }
          : { role: "ai", restored: true, data: { agent_name: "Assistant", summary: m.content } }
      );
      setMessages(restored);
      setSessionId(id);
      setShowLeftDrawer(false);
    } catch (err) {
      setMessages([{ role: "ai", error: err instanceof Error ? err.message : "The conversation could not be opened." }]);
    } finally {
      setOpeningSession(null);
    }
  };

  const exportCsv = (data: any) => {
    const csvCell = (val: unknown) => {
      const rawVal = val == null ? "" : String(val);
      const safe = /^[=+\-@\t\r]/.test(rawVal) ? `'${rawVal}` : rawVal;
      return `"${safe.replace(/"/g, '""')}"`;
    };
    const csvBody = [
      data.table.columns.map(csvCell).join(","),
      ...data.table.rows.map((e: string[]) => e.map(csvCell).join(",")),
    ].join("\n");
    const blob = new Blob([csvBody], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.setAttribute("href", url);
    link.setAttribute("download", `${String(data.agent_name || "agent").toLowerCase().replace(/\s+/g, "_")}_analysis.csv`);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  const SUGGESTIONS = [
    { q: "What requires my attention today?", icon: "alert", meta: "Approvals, exceptions, deadlines" },
    { q: "Why did revenue change this month?", icon: "trendingUp", meta: "Finance · Sales" },
    { q: "Which products are at risk of stockout?", icon: "box", meta: "Inventory" },
    { q: "Show overdue invoices", icon: "clock", meta: "Receivables" },
    { q: "Compare raw material supplier quotes", icon: "truck", meta: "Procurement" },
    { q: "Summarize agent activity this week", icon: "bot", meta: "Agents" },
  ];

  const approvalsCount = Array.isArray(homeData?.approvals) ? homeData.approvals.length : null;

  return (
    <main className="main home-layout">

      {/* Left Column: Conversation History */}
      <div className={`home-side-panel home-side-left ${showLeftDrawer ? "open" : ""}`}>
        <button type="button" className="ds-btn ds-btn-ghost ds-btn-sm home-mobile-close" onClick={() => setShowLeftDrawer(false)} style={{ marginBottom: 12, alignSelf: "flex-end" }}>
          <Icon name="x" size={14} /> Close
        </button>
        <button
          type="button"
          onClick={startNewConversation}
          disabled={isSearching}
          className="ds-btn ds-btn-secondary ds-btn-md"
          style={{ width: "100%", justifyContent: "flex-start", marginBottom: 24 }}
        >
          <Icon name="plus" size={15} /> New conversation
        </button>

        <div className="panel-title">Conversations</div>
        {conversations === null && !conversationsError ? (
          <div className="skeleton" style={{ height: 56, borderRadius: 10 }} />
        ) : conversationsError && !conversations ? (
          <div className="panel-empty">Conversations could not be loaded.</div>
        ) : conversations && conversations.length > 0 ? (
          <div className="conv-list">
            {conversations.map((c) => (
              <button
                key={c.session_id}
                type="button"
                className={`conv-item ${c.session_id === sessionId ? "active" : ""}`}
                onClick={() => openConversation(c.session_id)}
                aria-current={c.session_id === sessionId ? "true" : undefined}
                disabled={isSearching || openingSession !== null}
              >
                <span className="conv-title">{c.title}</span>
                <span className="conv-meta">
                  {timeAgo(c.updated_at)} · {c.turns} {c.turns === 1 ? "question" : "questions"}
                </span>
              </button>
            ))}
          </div>
        ) : (
          <div className="panel-empty">No conversations yet. Ask a question to start one.</div>
        )}
      </div>

      {/* Center Column: Command Center */}
      <div className="home-center">
        <div className="home-subbar">
          <div className="flex items-center gap-2 text-sm" style={{ color: "var(--text-dim)" }}>
            <span
              className="status-dot"
              title={error ? "Dashboard data failed to load" : homeData ? "Dashboard data loaded" : "Loading dashboard data"}
              style={error ? { background: "var(--danger)", boxShadow: "0 0 0 3px var(--danger-soft)" } : homeData ? undefined : { background: "var(--text-faint)", boxShadow: "0 0 0 3px var(--surface-2)" }}
            />
            <span className="font-medium" style={{ color: "var(--text)" }}>AI Command Center</span>
          </div>
          <div className="home-mobile-toggles">
            <button type="button" className="ds-btn ds-btn-secondary ds-btn-sm" onClick={() => { setShowLeftDrawer((v) => !v); setShowRightDrawer(false); }}>Conversations</button>
            <button type="button" className="ds-btn ds-btn-secondary ds-btn-sm" onClick={() => { setShowRightDrawer((v) => !v); setShowLeftDrawer(false); }}>
              Insights{approvalsCount ? ` · ${approvalsCount}` : ""}
            </button>
          </div>
        </div>

        <div className="home-scroll">
          {error && messages.length === 0 && (
            <div style={{ maxWidth: 720, width: "100%", margin: "0 auto 16px" }}>
              <ErrorState message={error} />
            </div>
          )}

          {messages.length === 0 ? (
            <div className="hero">
              <div className="hero-eyebrow">
                <span className="agent-avatar" style={{ width: 20, height: 20, borderRadius: 6 }}><Icon name="sparkles" size={12} /></span>
                Finance, sales, inventory and ops agents
              </div>
              <h1 className="hero-title">Ask your business anything</h1>
              <p className="hero-sub">
                Get answers grounded in your live ledger and operations data. Agents propose actions; you approve them.
              </p>
              <div className="suggest-grid">
                {SUGGESTIONS.map((s) => (
                  <button key={s.q} type="button" className="suggest-card" onClick={() => handleSearch(undefined, s.q)}>
                    <span className="suggest-icon"><Icon name={s.icon} size={15} /></span>
                    <span>
                      {s.q}
                      <span className="suggest-meta" style={{ display: "block", marginTop: 2 }}>{s.meta}</span>
                    </span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="thread">
              {messages.map((msg, idx) => (
                msg.role === "user" ? (
                  <div key={idx} className="msg-user">{msg.content}</div>
                ) : (
                  <div key={idx} className="msg-ai">
                    {msg.error ? (
                      <div className="ds-state-box ds-state-error" role="alert" style={{ padding: 16, textAlign: "left", alignItems: "flex-start", color: "var(--danger)" }}>
                        {msg.error}
                      </div>
                    ) : (
                      <>
                        <div className="msg-ai-head">
                          <span className="agent-avatar"><Icon name="sparkles" size={14} /></span>
                          <span className="text-sm font-semibold">{msg.data.agent_name}</span>
                          {msg.restored ? null : msg.data.sources?.length ? (
                            <span className="ds-badge ds-badge-success">Used ERP data</span>
                          ) : (
                            <span className="ds-badge ds-badge-neutral">No ERP data looked up</span>
                          )}
                          <button
                            type="button"
                            onClick={() => playTTS(msg.data.summary || msg.data.recommendation || "Analysis completed.", idx)}
                            className="ds-btn ds-btn-ghost ds-btn-sm"
                            style={{ marginLeft: "auto", color: playingIdx === idx ? "var(--accent)" : undefined }}
                            aria-pressed={playingIdx === idx}
                            title="Listen to a spoken summary"
                          >
                            <Icon name={playingIdx === idx ? "stop" : "volume"} size={14} />
                            {playingIdx === idx ? "Stop" : "Listen"}
                          </button>
                        </div>

                        <div className="answer-card">
                          <div className="answer-section">
                            <div className="section-label">Summary</div>
                            <p className="answer-summary">{msg.data.summary}</p>
                          </div>

                          {msg.data.findings?.length > 0 && (
                            <div className="answer-section">
                              <div className="section-label">Evidence</div>
                              <div className="evidence-grid">
                                {msg.data.findings.map((f: any, i: number) => (
                                  <div key={i} className="evidence-tile">
                                    <div className="label">{f.label}</div>
                                    <div className="value">{f.value}</div>
                                  </div>
                                ))}
                              </div>
                              {msg.data.evidence && <p className="text-sm text-dim mt-3">{msg.data.evidence}</p>}
                            </div>
                          )}

                          {msg.data.table && (
                            <div className="answer-section">
                              <div className="section-label">
                                <span>Analysis table</span>
                                <button type="button" className="ds-btn ds-btn-secondary ds-btn-sm" onClick={() => exportCsv(msg.data)} style={{ textTransform: "none", letterSpacing: 0 }}>
                                  <Icon name="download" size={13} /> Export CSV
                                </button>
                              </div>
                              <div className="table-wrapper" style={{ boxShadow: "none" }}>
                                <table>
                                  <thead>
                                    <tr>
                                      {msg.data.table.columns.map((c: string, i: number) => (
                                        <th key={i}>{c}</th>
                                      ))}
                                    </tr>
                                  </thead>
                                  <tbody>
                                    {msg.data.table.rows.map((r: string[], i: number) => (
                                      <tr key={i}>
                                        {r.map((c: string, j: number) => (
                                          <td key={j}>{c}</td>
                                        ))}
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            </div>
                          )}

                          {msg.data.recommendation && (
                            <div className="answer-section">
                              <div className="section-label">Recommendation</div>
                              <p className="answer-summary">{msg.data.recommendation}</p>

                              {msg.data.actions && msg.data.actions.map((act: any, i: number) => (
                                <div key={i} className="action-card">
                                  <div className="font-semibold text-sm">{act.title || `Proposed change: ${String(act.tool || "ERP update").replaceAll("_", " ")}`}</div>
                                  {/* The API names the tool and the approval; details are optional */}
                                  <ul>
                                    {(act.details?.length ? act.details : ["Waiting for a decision on the Approvals page"]).map((d: string, j: number) => (
                                      <li key={j}>{d}</li>
                                    ))}
                                  </ul>
                                  {act.status ? (
                                    <span className={`ds-badge ${String(act.status).includes("Approved") ? "ds-badge-success" : "ds-badge-neutral"}`}>{act.status}</span>
                                  ) : (
                                    <Link href="/approvals" className="ds-btn ds-btn-primary ds-btn-md">
                                      Review in Approvals <Icon name="arrowRight" size={14} />
                                    </Link>
                                  )}
                                </div>
                              ))}
                            </div>
                          )}

                          {msg.data.sources?.length > 0 && (
                            <div className="answer-section" style={{ paddingTop: 14, paddingBottom: 14, background: "var(--bg)" }}>
                              <div className="flex items-center gap-2" style={{ flexWrap: "wrap" }}>
                                <span className="text-xs text-faint">Sources</span>
                                {msg.data.sources.map((src: string, i: number) => (
                                  <span key={i} className="ds-badge ds-badge-neutral" style={{ fontWeight: 500 }}>{src}</span>
                                ))}
                              </div>
                            </div>
                          )}
                        </div>

                        <div className="flex gap-2" style={{ flexWrap: "wrap" }}>
                          <button type="button" className="ds-btn ds-btn-secondary ds-btn-sm" onClick={() => handleSearch(undefined, "Show evidence")}>Show evidence</button>
                          <button type="button" className="ds-btn ds-btn-secondary ds-btn-sm" onClick={() => handleSearch(undefined, "Create Report")}>Create report</button>
                        </div>
                      </>
                    )}
                  </div>
                )
              ))}

              {isSearching && (
                <div className="msg-ai" aria-live="polite">
                  <div className="thinking">
                    <span className="agent-avatar"><Icon name="sparkles" size={14} /></span>
                    Analyzing your data
                    <span className="thinking-dots" aria-hidden="true"><i /><i /><i /></span>
                  </div>
                  <div className="skeleton" style={{ height: 160, borderRadius: 14 }} />
                </div>
              )}
              <div ref={messagesEndRef} />
            </div>
          )}
        </div>

        {/* Composer */}
        <div className="composer-wrap">
          <form onSubmit={(e) => handleSearch(e)} className="composer">
            <textarea
              className="composer-input"
              rows={1}
              placeholder="Ask, analyze or take action across your business…"
              aria-label="Ask the AI command center"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                e.target.style.height = "auto";
                e.target.style.height = `${Math.min(e.target.scrollHeight, 200)}px`;
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  if (!isSearching) handleSearch();
                }
              }}
              disabled={isSearching}
            />
            <div className="composer-bar">
              <div className="composer-chips" role="group" aria-label="Focus area for the AI">
                {FOCUS_AREAS.map((agent) => (
                  <button
                    key={agent}
                    type="button"
                    className="chip"
                    aria-pressed={contextAgent === agent}
                    onClick={() => setContextAgent(agent)}
                  >
                    {agent}
                  </button>
                ))}
              </div>
              <div className="composer-actions">
                <button type="button" className="icon-btn" onClick={() => setIsVoiceStudioOpen(true)} aria-label="Open voice mode" title="Voice mode">
                  <Icon name="wave" size={16} />
                </button>
                <button type="submit" className="icon-btn primary" disabled={isSearching || !query.trim()} aria-label="Send" title="Send (Enter)">
                  <Icon name="arrowUp" size={16} strokeWidth={2.2} />
                </button>
              </div>
            </div>
          </form>
          <div className="composer-hint">
            <span className="kbd">Enter</span> to send · <span className="kbd">Shift</span>+<span className="kbd">Enter</span> for a new line · Actions always go to Approvals first
          </div>
        </div>
      </div>

      {/* Right Column: Operational Widgets */}
      <div className={`home-side-panel home-side-right ${showRightDrawer ? "open" : ""}`}>
        <button type="button" className="ds-btn ds-btn-ghost ds-btn-sm home-mobile-close" onClick={() => setShowRightDrawer(false)} style={{ marginBottom: 12, alignSelf: "flex-end" }}>
          <Icon name="x" size={14} /> Close
        </button>

        <section className="panel-section">
          <h2 className="panel-title">AI insights</h2>
          {homeData?.insights ? (
            homeData.insights.length ? homeData.insights.map((ins: any, i: number) => (
              <div key={i} className="panel-card">
                <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 2 }}>{ins.title}</div>
                <div style={{ fontSize: 12, color: "var(--text-dim)" }}>{ins.desc}</div>
              </div>
            )) : <div className="panel-empty">No insights right now.</div>
          ) : error ? (
            <div className="panel-empty">Unavailable</div>
          ) : (
            <div className="skeleton" style={{ height: 64, borderRadius: 10 }} />
          )}
        </section>

        <section className="panel-section">
          <h2 className="panel-title">
            Pending approvals
            {approvalsCount ? <span className="count">{approvalsCount}</span> : null}
          </h2>
          {homeData?.approvals ? (
            homeData.approvals.length ? homeData.approvals.map((app: any, i: number) => (
              <Link key={i} href="/approvals" className="panel-card">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8, marginBottom: 6 }}>
                  <div style={{ fontSize: 13, fontWeight: 600 }}>{app.title}</div>
                  {app.risk && <span className="ds-badge ds-badge-warning">{app.risk}</span>}
                </div>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span style={{ fontSize: 14, fontWeight: 600, fontVariantNumeric: "tabular-nums" }}>{app.amount}</span>
                  <span className="text-xs" style={{ color: "var(--accent)", display: "inline-flex", alignItems: "center", gap: 2 }}>
                    Review <Icon name="chevronRight" size={12} />
                  </span>
                </div>
              </Link>
            )) : <div className="panel-empty">You&apos;re all caught up.</div>
          ) : error ? (
            <div className="panel-empty">Unavailable</div>
          ) : (
            <div className="skeleton" style={{ height: 84, borderRadius: 10 }} />
          )}
        </section>

        <section className="panel-section">
          <h2 className="panel-title">Agent activity</h2>
          {homeData?.activity ? (
            homeData.activity.length ? (
              <div className="timeline">
                {homeData.activity.map((act: any, i: number) => (
                  <div key={i} className="timeline-item">
                    <div style={{ fontSize: 12, fontWeight: 600 }}>{act.agent}</div>
                    <div style={{ fontSize: 12, color: "var(--text-dim)" }}>{act.action}</div>
                    <div style={{ fontSize: 11, color: "var(--text-faint)", marginTop: 1 }}>{act.time}</div>
                  </div>
                ))}
              </div>
            ) : <div className="panel-empty">No agent activity yet.</div>
          ) : error ? (
            <div className="panel-empty">Unavailable</div>
          ) : (
            <div className="skeleton" style={{ height: 44, borderRadius: 10 }} />
          )}
        </section>
      </div>

      <AmbientVoiceStudio
        isOpen={isVoiceStudioOpen}
        onClose={() => setIsVoiceStudioOpen(false)}
        onTranscriptSubmitted={(t) => {
          setQuery(t);
          handleSearch(undefined, t);
        }}
      />

    </main>
  );
}

export default function AICommandCenter() {
  return (
    <Suspense fallback={<div className="skeleton" style={{ height: '100vh', width: '100%' }}></div>}>
      <AICommandCenterContent />
    </Suspense>
  );
}
