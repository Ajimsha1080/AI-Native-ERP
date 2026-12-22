"use client";

import { useCallback, useEffect, useState, type ButtonHTMLAttributes, type CSSProperties, type ReactNode } from "react";
import { useAuth } from "@/lib/auth-context";
import { apiClient } from "@/lib/api-client";
import { ErrorState } from "./ErrorState";
import { RoleBadge } from "./RoleBadge";
import { Icon } from "./Icon";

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
  return (
    <div role={notice.ok ? "status" : "alert"} className={`auth-message ${notice.ok ? "success" : "error"}`} style={{ marginBottom: 0 }}>
      <Icon name={notice.ok ? "check" : "alert"} size={15} />
      <span>{notice.text}</span>
    </div>
  );
}

export function Page({ title, subtitle, actions, children }: { title: string; subtitle: string; actions?: ReactNode; children: ReactNode }) {
  const { user } = useAuth();
  return (
    <main className="main">
      <div className="content page-content">
        <header className="page-head">
          <div style={{ minWidth: 0 }}>
            <div className="page-head-title">
              <h1>{title}</h1>
              <RoleBadge role={user?.role} />
            </div>
            <p className="page-head-sub">{subtitle}</p>
          </div>
          {actions && <div className="page-head-actions">{actions}</div>}
        </header>
        {children}
      </div>
    </main>
  );
}

/** Section switcher shown under a page header. */
export function TabBar<K extends string>({ tabs, active, onChange, label = "Sections" }: { tabs: Record<K, string>; active: K; onChange: (key: K) => void; label?: string }) {
  return (
    <div className="ds-tabs page-tabs" role="tablist" aria-label={label}>
      {(Object.keys(tabs) as K[]).map((key) => (
        <button key={key} type="button" role="tab" className="ds-tab" aria-selected={active === key} onClick={() => onChange(key)}>
          {tabs[key]}
        </button>
      ))}
    </div>
  );
}

/** Shows loading and error states, and the content once the data is there. */
export function Loaded<T>({ state, children }: { state: { data: T | null; error: string | null; reload: () => void }; children: (data: T) => ReactNode }) {
  if (state.error) return <ErrorState message={state.error} onRetry={state.reload} />;
  if (state.data === null) return <div className="skeleton" style={{ height: "240px", borderRadius: "var(--radius-xl)" }} />;
  return <>{children(state.data)}</>;
}

export function Panel({ title, actions, children }: { title?: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="panel">
      {(title || actions) && (
        <div className="panel-head">
          <h2>{title}</h2>
          {actions && <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>{actions}</div>}
        </div>
      )}
      <div className="panel-body">{children}</div>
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
    <div className="kpi-grid">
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
  if (rows.length === 0)
    return (
      <div className="table-empty">
        <span className="empty-state-icon" aria-hidden="true"><Icon name="list" size={16} /></span>
        <span>{empty}</span>
      </div>
    );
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
  const tone = GOOD.includes(key) ? "success" : BAD.includes(key) ? "danger" : "warning";
  return <span className={`ds-badge ds-badge-${tone} status-badge`}>{value.replaceAll("_", " ")}</span>;
}

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="ds-overlay" style={{ zIndex: 10000 }} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div role="dialog" aria-modal="true" aria-label={title} className="ds-dialog" style={{ maxWidth: wide ? 820 : 520 }}>
        <div className="modal-head">
          <h2>{title}</h2>
          <button type="button" aria-label="Close" onClick={onClose} className="ds-btn ds-btn-ghost ds-btn-icon">
            <Icon name="x" />
          </button>
        </div>
        <div className="modal-body">{children}</div>
      </div>
    </div>
  );
}

export const inputStyle: CSSProperties = { width: "100%", height: "36px", padding: "0 12px", borderRadius: "var(--radius-md)", background: "var(--surface)", color: "var(--text)", border: "1px solid var(--border)", boxShadow: "var(--shadow-xs)", fontSize: "13px", fontFamily: "inherit" };
export const formStyle: CSSProperties = { display: "flex", flexDirection: "column", gap: "14px" };

export function Labeled({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label style={{ display: "block" }}>
      <span className="ds-label" style={{ display: "block", marginBottom: "6px", fontWeight: 500, color: "var(--text)" }}>{label}</span>
      {children}
      {hint && <span className="text-xs text-faint" style={{ display: "block", marginTop: "4px" }}>{hint}</span>}
    </label>
  );
}

export function Button({ children, primary, danger, small, className = "", ...rest }: { primary?: boolean; danger?: boolean; small?: boolean } & ButtonHTMLAttributes<HTMLButtonElement>) {
  const variant = primary ? "ds-btn-primary" : danger ? "ds-btn-secondary ds-btn-danger-text" : "ds-btn-secondary";
  return (
    <button type="button" {...rest} className={`ds-btn ${variant} ${small ? "ds-btn-sm" : "ds-btn-md"} ${className}`.trim()}>
      {children}
    </button>
  );
}
