"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { Button, Kpis, Labeled, Loaded, Notice, Page, Panel, Status, Table, formStyle, inputStyle, useAction, useLoad } from "@/components/ui";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";

interface Agent {
  id: string;
  name: string;
  description: string | null;
  type: string;
  status: string;
  total_executions: number;
  success_rate: number | null;
  total_tokens_used: number;
}

interface Tool {
  name: string;
  description: string;
  changes_data: boolean;
  allowed: boolean;
}

interface Execution {
  id: string;
  status: string;
  prompt: string | null;
  output: string | null;
  error_message: string | null;
  started_at: string | null;
}

export default function AgentPage() {
  const { id } = useParams<{ id: string }>();
  const { canPerform } = useAuth();
  const isAdmin = canPerform(["owner", "admin"]);
  const canRun = canPerform(["owner", "admin", "manager"]);
  const base = `/api/v1/agents/${encodeURIComponent(id)}`;
  const agent = useLoad<Agent>(base);
  const tools = useLoad<Tool[]>(`${base}/tools`);
  const runs = useLoad<{ items: Execution[]; total: number }>(`${base}/executions?page_size=20`);
  const { busy, notice, run } = useAction();
  const [prompt, setPrompt] = useState("");

  const toggleTool = async (tool: Tool) => {
    const allowed = (tools.data || []).filter((t) => (t.name === tool.name ? !t.allowed : t.allowed)).map((t) => t.name);
    await run(() => apiClient.put(`${base}/tools`, { tools: allowed }), "The permissions were saved.");
    tools.reload();
  };
  const execute = async (e: React.FormEvent) => {
    e.preventDefault();
    const done = await run(() => apiClient.post(`${base}/execute`, { prompt }), "The agent has answered. See the latest run.");
    if (done) setPrompt("");
    runs.reload();
    agent.reload();
  };

  return (
    <Page title="Agent" subtitle={agent.data?.name || ""} actions={<Link href="/agents" className="btn btn-secondary text-xs">All agents</Link>}>
      <Notice notice={notice} />
      <Loaded state={agent}>
        {(a) => (
          <>
            <Kpis items={[
              { label: "Status", value: a.status },
              { label: "Runs", value: a.total_executions },
              { label: "Successful", value: a.success_rate === null ? "—" : `${Math.round(a.success_rate * 100)}%` },
              { label: "Tokens used", value: a.total_tokens_used.toLocaleString() },
            ]} />
            {a.description && <p className="text-sm">{a.description}</p>}
            {canRun && a.status === "active" && (
              <Panel title="Give the agent a task">
                <form onSubmit={execute} style={formStyle}>
                  <Labeled label="Task"><textarea required rows={3} maxLength={10000} style={inputStyle} value={prompt} onChange={(e) => setPrompt(e.target.value)} /></Labeled>
                  <div><Button primary type="submit" disabled={busy}>{busy ? "Working..." : "Run"}</Button></div>
                </form>
              </Panel>
            )}
          </>
        )}
      </Loaded>
      <Panel title="Tool permissions">
        <p className="text-xs text-dim" style={{ marginBottom: "12px" }}>A tool that changes data only lets the agent propose the change. A person must approve it.</p>
        <Loaded state={tools}>
          {(list) => (
            <Table empty="No tools." head={["Tool", "What it does", "Access", "Allowed"]}
              rows={list.map((t) => ({
                key: t.name,
                cells: [
                  <span key="n" className="mono text-xs">{t.name}</span>, t.description, t.changes_data ? "Proposes changes" : "Reads",
                  <input key="a" type="checkbox" aria-label={`Allow ${t.name}`} checked={t.allowed} disabled={!isAdmin || busy} onChange={() => toggleTool(t)} />,
                ],
              }))} />
          )}
        </Loaded>
      </Panel>
      <Panel title="Latest runs">
        <Loaded state={runs}>
          {(list) => (
            <Table empty="This agent has not run yet." head={["Started", "Task", "Result", "Status"]}
              rows={list.items.map((r) => ({
                key: r.id,
                cells: [
                  r.started_at ? new Date(r.started_at).toLocaleString() : "—", r.prompt || "—",
                  <div key="o" style={{ whiteSpace: "pre-wrap", maxWidth: "480px" }}>{r.error_message || r.output || "—"}</div>, <Status key="s" value={r.status} />,
                ],
              }))} />
          )}
        </Loaded>
      </Panel>
    </Page>
  );
}
