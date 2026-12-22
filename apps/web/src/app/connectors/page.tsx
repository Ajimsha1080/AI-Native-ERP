"use client";

import { useState } from "react";
import { Button, Labeled, Loaded, Modal, Notice, Page, Panel, Status, Table, formStyle, inputStyle, useAction, useLoad } from "@/components/ui";
import { formValues } from "@/components/erp";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useConfirm } from "@/components/ds/ConfirmDialog";

interface Provider {
  id: string;
  name: string;
  category: string;
  adapter: "native" | "rest";
  required_credentials: string[];
}

interface Connector {
  id: string;
  name: string;
  provider: string | null;
  status: string;
  last_error: string | null;
  last_sync_at: string | null;
  last_sync_error: string | null;
  webhook_path: string | null;
}

interface SyncLogEntry {
  id: string;
  sync_type: string;
  status: string;
  sync_start_time: string | null;
  total_records: number;
  success_count: number;
  failed_count: number;
  error_message: string | null;
  error_details?: { errors?: Array<{ entity?: string; page?: number; row?: number; error?: string }>; failed?: string[] } | null;
}

const label = (key: string) => key.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

export default function ConnectorsPage() {
  const { canPerform } = useAuth();
  const canSync = canPerform(["owner", "admin", "manager"]);
  const isAdmin = canPerform(["owner", "admin"]);
  const connectors = useLoad<Connector[]>("/api/v1/connectors");
  const providers = useLoad<Provider[]>("/api/v1/connectors/available");
  const { busy, notice, run } = useAction();
  const confirm = useConfirm();
  const [adding, setAdding] = useState<Provider | null>(null);
  const [logsFor, setLogsFor] = useState<Connector | null>(null);
  const logs = useLoad<SyncLogEntry[]>(logsFor ? `/api/v1/connectors/${logsFor.id}/sync-logs` : null);

  // The API reports a failed connection or sync in the body
  const check = async (request: Promise<{ ok?: boolean; status: string; message: string }>) => {
    const result = await request;
    if (result.ok === false || result.status === "failed") throw new Error(result.message);
  };
  const connect = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!adding) return;
    const testOnly = ((e.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null)?.value === "test";
    const { name, webhook_secret, ...credentials } = formValues(e.currentTarget);
    const body = { integration_type: adding.id, credentials };
    if (testOnly) {
      await run(() => check(apiClient.post("/api/v1/connectors/test", body)), "The connection works.");
    } else if (await run(() => apiClient.post("/api/v1/connectors", { ...body, name, webhook_secret }), `${adding.name} is connected.`)) {
      setAdding(null);
      connectors.reload();
    }
  };
  const act = async (action: () => Promise<unknown>, text: string) => {
    await run(action, text);
    connectors.reload();
  };

  return (
    <Page title="Connectors" subtitle="Sync customers, products and orders from the other systems you use">
      <Notice notice={notice} />
      <Panel title="Connected">
        <Loaded state={connectors}>
          {(list) => (
            <Table empty="Nothing is connected yet." head={["Name", "Provider", "Status", "Last sync", "Webhook address", ...(canSync ? ["Actions"] : [])]}
              rows={list.map((c) => ({
                key: c.id,
                cells: [
                  c.name, c.provider || "—",
                  <div key="s"><Status value={c.status} />{(c.last_error || c.last_sync_error) && <div className="text-xs" style={{ color: "var(--danger)" }}>{c.last_error || c.last_sync_error}</div>}</div>,
                  c.last_sync_at ? new Date(`${c.last_sync_at}Z`).toLocaleString() : "Never", c.webhook_path ? <span key="w" className="mono text-xs">{c.webhook_path}</span> : "—",
                  ...(canSync ? [
                    <div key="x" style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                      <Button small disabled={busy} onClick={() => act(() => check(apiClient.post(`/api/v1/connectors/${c.id}/sync`)), "The sync is complete.")}>Sync now</Button>
                      {(c.provider === "shopify" || c.provider === "quickbooks") && (
                        <Button small disabled={busy} onClick={() => act(() => apiClient.post(`/api/v1/connectors/${c.id}/import`), "Import queued in the background.")}>Import records</Button>
                      )}
                      <Button small onClick={() => setLogsFor(c)}>Logs</Button>
                      {isAdmin && <Button small danger disabled={busy} onClick={async () => { if (await confirm({ title: `Disconnect ${c.name}?`, description: "Its stored credentials will be permanently deleted.", confirmLabel: "Disconnect", danger: true })) act(() => apiClient.delete(`/api/v1/connectors/${c.id}`), "Disconnected."); }}>Disconnect</Button>}
                    </div>,
                  ] : []),
                ],
              }))} />
          )}
        </Loaded>
      </Panel>
      <Panel title="Available">
        <Loaded state={providers}>
          {(list) => (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(240px, 1fr))", gap: "16px" }}>
              {list.map((p) => (
                <div key={p.id} style={{ border: "1px solid var(--border)", borderRadius: "8px", padding: "16px" }}>
                  <div className="font-semibold">{p.name}</div>
                  <p className="text-xs text-dim" style={{ margin: "4px 0 12px" }}>{p.category}. {p.adapter === "native" ? "Has its own adapter." : "Uses your own REST endpoint; there is no dedicated adapter."}</p>
                  {isAdmin && <Button onClick={() => setAdding(p)}>Connect</Button>}
                </div>
              ))}
            </div>
          )}
        </Loaded>
      </Panel>
      {adding && (
        <Modal title={`Connect ${adding.name}`} onClose={() => setAdding(null)}>
          <form onSubmit={connect} autoComplete="off" style={formStyle}>
            <Labeled label="Name"><input name="name" maxLength={255} defaultValue={adding.name} style={inputStyle} /></Labeled>
            {adding.required_credentials.map((key) => (
              <Labeled key={key} label={label(key)}><input name={key} required type={/token|key|secret|password/.test(key) ? "password" : "text"} autoComplete="off" style={inputStyle} /></Labeled>
            ))}
            {adding.adapter === "rest" && <Labeled label="API key (if needed)"><input name="api_key" type="password" autoComplete="off" style={inputStyle} /></Labeled>}
            <Labeled label="Webhook secret (optional)" hint="The secret the provider signs its webhooks with. At least 16 characters."><input name="webhook_secret" type="password" minLength={16} autoComplete="off" style={inputStyle} /></Labeled>
            <Notice notice={notice} />
            <div style={{ display: "flex", gap: "8px" }}>
              <Button type="submit" value="test" disabled={busy}>Test</Button>
              <Button primary type="submit" value="save" disabled={busy}>Connect</Button>
            </div>
          </form>
        </Modal>
      )}
      {logsFor && (
        <Modal title={`Sync & Import Logs — ${logsFor.name}`} onClose={() => setLogsFor(null)}>
          <Loaded state={logs}>
            {(entries) => (
              <Table
                empty="No sync or import logs yet."
                head={["When", "Type", "Status", "Imported / Failed", "Errors"]}
                rows={entries.map((l) => {
                  const rowErrors = l.error_details?.errors || [];
                  const failedParts = l.error_details?.failed || [];
                  return {
                    key: l.id,
                    cells: [
                      l.sync_start_time ? new Date(l.sync_start_time).toLocaleString() : "—",
                      l.sync_type,
                      <Status key="st" value={l.status} />,
                      `${l.success_count} / ${l.failed_count}`,
                      <div key="err" className="text-xs" style={{ color: "var(--danger)" }}>
                        {l.error_message && <div>{l.error_message}</div>}
                        {failedParts.length > 0 && <div>Failed: {failedParts.join(", ")}</div>}
                        {rowErrors.slice(0, 5).map((e, i) => (
                          <div key={i}>{e.entity || "row"} #{e.row ?? i + 1}: {e.error}</div>
                        ))}
                        {rowErrors.length > 5 && <div>+{rowErrors.length - 5} more errors</div>}
                        {!l.error_message && failedParts.length === 0 && rowErrors.length === 0 && <span className="text-dim">—</span>}
                      </div>,
                    ],
                  };
                })}
              />
            )}
          </Loaded>
        </Modal>
      )}
    </Page>
  );
}
