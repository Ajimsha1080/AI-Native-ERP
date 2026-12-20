"use client";

import { useState } from "react";
import { Button, Labeled, Loaded, Modal, Notice, Page, Panel, Status, Table, formStyle, inputStyle, useAction, useLoad } from "@/components/ui";
import { formValues } from "@/components/erp";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useConfirm } from "@/components/ds/ConfirmDialog";

interface Workflow {
  id: string;
  name: string;
  description: string | null;
  status: string;
  trigger_config: { cron?: string } | null;
  total_executions: number;
  successful_executions: number;
  last_execution_at: string | null;
}

interface Execution {
  id: string;
  status: string;
  trigger_type: string;
  started_at: string;
  error_message: string | null;
  steps_completed: number;
  total_steps: number | null;
}

const time = (value: string | null) => (value ? new Date(`${value}Z`).toLocaleString() : "Never");

export default function WorkflowsPage() {
  const { canPerform } = useAuth();
  const canEdit = canPerform(["owner", "admin", "manager"]);
  const state = useLoad<Workflow[]>("/api/v1/workflows");
  const { busy, notice, run } = useAction();
  const confirm = useConfirm();
  const [creating, setCreating] = useState(false);
  const [steps, setSteps] = useState([1]);
  const [history, setHistory] = useState<Workflow | null>(null);

  const act = async (action: () => Promise<unknown>, text: string) => {
    const done = await run(action, text);
    state.reload();
    return done;
  };
  const create = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const { name, description, cron, ...values } = formValues(e.currentTarget);
    const body = { name, description, cron, steps: steps.map((n) => ({ name: values[`name-${n}`], prompt: values[`prompt-${n}`] })) };
    if (await act(() => apiClient.post("/api/v1/workflows", body), "The workflow was created.")) {
      setCreating(false);
      setSteps([1]);
    }
  };
  const execute = (workflow: Workflow) =>
    act(async () => {
      const result: Execution = await apiClient.post(`/api/v1/workflows/${workflow.id}/execute`, { input_data: {} });
      if (result.status === "failed") throw new Error(result.error_message || "The workflow failed.");
    }, `${workflow.name} was started.`);

  return (
    <Page title="Workflows" subtitle="Repeated work for agents" actions={canEdit && <Button primary onClick={() => setCreating(true)}>New workflow</Button>}>
      <Notice notice={notice} />
      <Panel title="Workflows">
        <Loaded state={state}>
          {(list) => (
            <Table empty="No workflows yet." head={["Name", "Schedule (UTC)", "Status", "Runs", "Last run", "Actions"]}
              rows={list.map((w) => ({
                key: w.id,
                cells: [
                  <div key="n"><div className="font-medium">{w.name}</div><div className="text-xs text-dim">{w.description}</div></div>,
                  w.trigger_config?.cron ? <span key="c" className="mono">{w.trigger_config.cron}</span> : "Manual", <Status key="s" value={w.status} />,
                  `${w.successful_executions} of ${w.total_executions} successful`, time(w.last_execution_at),
                  <div key="x" style={{ display: "flex", gap: "6px" }}>
                    <Button small onClick={() => setHistory(w)}>History</Button>
                    {canEdit && (
                      <>
                        <Button small disabled={busy || w.status !== "active"} onClick={() => execute(w)}>Run now</Button>
                        <Button small disabled={busy} onClick={() => act(() => apiClient.put(`/api/v1/workflows/${w.id}`, { status: w.status === "active" ? "paused" : "active" }), "Saved.")}>{w.status === "active" ? "Pause" : "Activate"}</Button>
                        <Button small danger disabled={busy} onClick={async () => { if (await confirm({ title: `Delete ${w.name}?`, description: "This workflow and its execution history will be permanently deleted.", confirmLabel: "Delete", danger: true })) act(() => apiClient.delete(`/api/v1/workflows/${w.id}`), "The workflow was deleted."); }}>Delete</Button>
                      </>
                    )}
                  </div>,
                ],
              }))} />
          )}
        </Loaded>
      </Panel>
      {history && <History workflow={history} onClose={() => setHistory(null)} />}
      {creating && (
        <Modal wide title="New workflow" onClose={() => setCreating(false)}>
          <form onSubmit={create} style={formStyle}>
            <Labeled label="Name"><input name="name" required maxLength={255} style={inputStyle} /></Labeled>
            <Labeled label="Description (optional)"><input name="description" maxLength={2000} style={inputStyle} /></Labeled>
            <Labeled label="Schedule (optional)" hint="Cron expression in UTC. Example: 0 8 * * 1-5 runs at 08:00 from Monday to Friday."><input name="cron" maxLength={100} style={inputStyle} /></Labeled>
            {steps.map((n, i) => (
              <div key={n} style={{ border: "1px solid var(--border)", borderRadius: "8px", padding: "12px", ...formStyle }}>
                <Labeled label={`Step ${i + 1}`}><input name={`name-${n}`} required maxLength={100} placeholder="Name" style={inputStyle} /></Labeled>
                <Labeled label="Task for the agent"><textarea name={`prompt-${n}`} required maxLength={4000} rows={3} style={inputStyle} /></Labeled>
                {steps.length > 1 && <div><Button onClick={() => setSteps(steps.filter((s) => s !== n))}>Remove step</Button></div>}
              </div>
            ))}
            <div><Button onClick={() => setSteps([...steps, Math.max(...steps) + 1])}>Add step</Button></div>
            <p className="text-xs text-dim">Changes that an agent proposes wait under Approvals.</p>
            <Notice notice={notice} />
            <Button primary type="submit" disabled={busy}>Create</Button>
          </form>
        </Modal>
      )}
    </Page>
  );
}

function History({ workflow, onClose }: { workflow: Workflow; onClose: () => void }) {
  const state = useLoad<Execution[]>(`/api/v1/workflows/${workflow.id}/executions`);
  return (
    <Modal wide title={`Runs of ${workflow.name}`} onClose={onClose}>
      <Loaded state={state}>
        {(list) => (
          <Table empty="No runs yet." head={["Started", "Trigger", "Steps", "Status", "Error"]}
            rows={list.map((e) => ({ key: e.id, cells: [time(e.started_at), e.trigger_type, `${e.steps_completed} of ${e.total_steps ?? "—"}`, <Status key="s" value={e.status} />, e.error_message || "—"] }))} />
        )}
      </Loaded>
    </Modal>
  );
}
