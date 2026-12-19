"use client";

import Link from "next/link";
import { useState } from "react";
import { Button, Labeled, Loaded, Modal, Notice, Page, Panel, Status, Table, formStyle, formatDate, inputStyle, useAction, useLoad } from "@/components/ui";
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
  updated_at: string;
}

export default function AgentsPage() {
  const { canPerform } = useAuth();
  const canEdit = canPerform(["owner", "admin", "manager"]);
  const state = useLoad<{ items: Agent[]; total: number }>("/api/v1/agents?page_size=100");
  const { busy, notice, run } = useAction();
  const [creating, setCreating] = useState(false);

  const create = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = Object.fromEntries([...new FormData(e.currentTarget)].filter(([, value]) => value !== "")) as Record<string, string>;
    const slug = `${form.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 80)}-${Date.now().toString(36)}`;
    if (await run(() => apiClient.post("/api/v1/agents", { ...form, slug }), "The agent was created.")) {
      setCreating(false);
      state.reload();
    }
  };
  const toggle = async (agent: Agent) => {
    const status = agent.status === "active" ? "paused" : "active";
    if (await run(() => apiClient.put(`/api/v1/agents/${agent.id}`, { status }), `${agent.name} is now ${status}.`)) state.reload();
  };

  return (
    <Page title="AI Agents" subtitle="Agents of this workspace" actions={canEdit && <Button primary onClick={() => setCreating(true)}>New agent</Button>}>
      <Notice notice={notice} />
      <Loaded state={state}>
        {(data) => (
          <Panel title={`Agents (${data.total})`}>
            <Table
              empty="No agents yet. The assistant on the overview page works without one."
              head={["Agent", "Type", "Status", "Runs", "Successful", "Changed", "Actions"]}
              rows={data.items.map((a) => ({
                key: a.id,
                cells: [
                  <Link key="n" href={`/agents/${a.id}`} className="font-medium">{a.name}</Link>, a.type, <Status key="s" value={a.status} />,
                  a.total_executions, a.success_rate === null ? "—" : `${Math.round(a.success_rate * 100)}%`, formatDate(a.updated_at),
                  <div key="x" style={{ display: "flex", gap: "6px" }}>
                    <Link href={`/agents/${a.id}`} className="btn btn-secondary text-xs">Open</Link>
                    {canEdit && <Button small disabled={busy} onClick={() => toggle(a)}>{a.status === "active" ? "Pause" : "Activate"}</Button>}
                  </div>,
                ],
              }))}
            />
          </Panel>
        )}
      </Loaded>
      {creating && (
        <Modal title="New agent" onClose={() => setCreating(false)}>
          <form onSubmit={create} style={formStyle}>
            <Labeled label="Name"><input name="name" required maxLength={255} style={inputStyle} /></Labeled>
            <Labeled label="Type">
              <select name="type" style={inputStyle}>
                {AGENT_TYPES.map((t) => <option key={t} value={t}>{t.replaceAll("_", " ")}</option>)}
              </select>
            </Labeled>
            <Labeled label="Description"><input name="description" style={inputStyle} /></Labeled>
            <Labeled label="Instructions (optional)"><textarea name="system_prompt" rows={4} style={inputStyle} /></Labeled>
            <Notice notice={notice} />
            <Button primary type="submit" disabled={busy}>Create</Button>
          </form>
        </Modal>
      )}
    </Page>
  );
}

const AGENT_TYPES = ["general", "finance", "inventory", "procurement", "sales", "operations", "hr", "custom"];
