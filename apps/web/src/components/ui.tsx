"use client";

import { useCallback, useEffect, useState, type ButtonHTMLAttributes, type CSSProperties, type ReactNode } from "react";
import { useAuth } from "@/lib/auth-context";
import { apiClient } from "@/lib/api-client";
import { ErrorState } from "./ErrorState";
import { RoleBadge } from "./RoleBadge";

export const message = (error: unknown) => (error instanceof Error ? error.message : "The request failed.");
export const formatDate = (value?: string | null) => (value ? new Date(value).toLocaleDateString() : "—");

/** Data of one endpoint. `data` stays null until the API has answered; nothing is made up meanwhile. */
export function useLoad<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    if (!path) return;
    let current = true;
    apiClient.get(path).then(
      (result: T) => {
        if (!current) return;
        setData(result);
        setError(null);
      },
      (reason: unknown) => {
        if (current) setError(message(reason));
      }
    );
    return () => {
      current = false;
    };
  }, [path, version]);

  return { data, error, reload };
}

type Outcome = { ok: boolean; text: string };

/** Runs one change at a time and keeps its outcome for the user. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Outcome | null>(null);
  const run = async (change: () => Promise<unknown>, success: string): Promise<boolean> => {
    setBusy(true);
    setNotice(null);
    try {
      const result = (await change()) as { action_id?: string; detail?: string } | null | undefined;
      // A change above the approval limit is accepted, but not carried out yet
      setNotice({ ok: true, text: (result?.action_id && result.detail) || success });
      return true;
    } catch (error) {
      setNotice({ ok: false, text: message(error) });
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, notice, run };
}

export function Notice({ notice }: { notice: Outcome | null }) {
  if (!notice) return null;
  const color = notice.ok ? "var(--verified)" : "var(--danger)";
  return (
    <div role={notice.ok ? "status" : "alert"} style={{ border: `1px solid ${color}`, color, padding: "10px 14px", borderRadius: "8px", fontSize: "13px" }}>
      {notice.text}
    </div>
  );
}

export function Page({ title, subtitle, actions, children }: { title: string; subtitle: string; actions?: ReactNode; children: ReactNode }) {
  const { user } = useAuth();
  return (
    <main className="main">
      <div className="topbar">
        <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
          <span className="crumb">{title}</span>
          <span style={{ color: "var(--text-faint)" }}>/</span>
          <span className="crumb-sub">{subtitle}</span>
          <RoleBadge role={user?.role} />
        </div>
        {actions && <div style={{ marginLeft: "auto", display: "flex", gap: "8px" }}>{actions}</div>}
      </div>
      <div className="content" style={{ display: "flex", flexDirection: "column", gap: "24px" }}>{children}</div>
    </main>
  );
}

/** Shows loading and error states, and the content once the data is there. */
export function Loaded<T>({ state, children }: { state: { data: T | null; error: string | null; reload: () => void }; children: (data: T) => ReactNode }) {
  if (state.error) return <ErrorState message={state.error} onRetry={state.reload} />;
  if (state.data === null) return <div className="skeleton" style={{ height: "240px", borderRadius: "12px" }} />;
  return <>{children(state.data)}</>;
}

export function Panel({ title, actions, children }: { title?: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="panel" style={{ padding: "24px", borderRadius: "12px" }}>
      {(title || actions) && (
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "16px", gap: "12px" }}>
          <h2 className="font-semibold text-base" style={{ margin: 0 }}>{title}</h2>
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

export interface Kpi {
  label: string;
  value: string | number;
  delta?: string;
  trend?: string;
}

export function Kpis({ items }: { items: Kpi[] }) {
  return (
    <div className="kpi-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))" }}>
      {items.map((kpi) => (
        <div key={kpi.label} className="kpi-card">
          <div className="kpi-label">{kpi.label}</div>
          <div className="kpi-val">{kpi.value}</div>
          {kpi.delta && <div className={`kpi-delta ${kpi.trend || "flat"}`}>{kpi.delta}</div>}
        </div>
      ))}
    </div>
  );
}

export function Table({ head, rows, empty }: { head: string[]; rows: { key: string; cells: ReactNode[] }[]; empty: string }) {
  if (rows.length === 0) return <p className="text-sm text-dim">{empty}</p>;
  return (
    <div className="table-wrapper">
      <table>
        <thead>
          <tr>{head.map((name) => <th key={name}>{name}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key}>{row.cells.map((cell, i) => <td key={i}>{cell}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const GOOD = ["active", "connected", "completed", "paid", "posted", "approved", "delivered", "received", "indexed", "healthy", "ready"];
const BAD = ["failed", "error", "void", "cancelled", "rejected", "overdue", "past_due", "suspended"];

export function Status({ value }: { value: string }) {
  const key = value.toLowerCase();
  const kind = GOOD.includes(key) ? "active" : BAD.includes(key) ? "error" : "warning";
  return <span className={`badge ${kind}`}>{value.replaceAll("_", " ")}</span>;
}

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  return (
    <div role="dialog" aria-modal="true" aria-label={title} style={{ position: "fixed", inset: 0, background: "rgba(0,0,0,0.6)", display: "flex", alignItems: "center", justifyContent: "center", zIndex: 10000, padding: "24px" }}>
      <div style={{ background: "var(--surface)", border: "1px solid var(--border)", borderRadius: "16px", padding: "28px", width: "100%", maxWidth: wide ? "820px" : "520px", maxHeight: "90vh", overflowY: "auto" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "20px" }}>
          <h2 className="font-semibold text-lg">{title}</h2>
          <button type="button" aria-label="Close" onClick={onClose} style={{ background: "transparent", border: "none", color: "var(--text-dim)", fontSize: "20px", cursor: "pointer" }}>✕</button>
        </div>
        {children}
      </div>
    </div>
  );
}

export const inputStyle: CSSProperties = { width: "100%", padding: "10px 12px", borderRadius: "8px", background: "var(--bg)", color: "var(--text)", border: "1px solid var(--border)" };
export const formStyle: CSSProperties = { display: "flex", flexDirection: "column", gap: "14px" };

export function Labeled({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label style={{ display: "block" }}>
      <span className="text-xs font-semibold text-dim" style={{ display: "block", marginBottom: "6px" }}>{label}</span>
      {children}
      {hint && <span className="text-xs text-faint" style={{ display: "block", marginTop: "4px" }}>{hint}</span>}
    </label>
  );
}

export function Button({ children, primary, danger, small, ...rest }: { primary?: boolean; danger?: boolean; small?: boolean } & ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type="button"
      {...rest}
      className={`btn ${primary ? "btn-primary" : "btn-secondary"} text-xs`}
      style={{ ...(primary ? { background: "var(--ai-core)" } : {}), ...(danger ? { color: "var(--danger)" } : {}), ...(small ? { padding: "4px 10px" } : {}) }}
    >
      {children}
    </button>
  );
}
