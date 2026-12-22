import type { InputHTMLAttributes, ReactNode } from "react";
import { Icon } from "./Icon";

function BrandMark() {
  return (
    <div className="auth-brand">
      <span className="brand-mark" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" width="14" height="14">
          <path d="M12 3L4 7v10l8 4 8-4V7l-8-4z" stroke="currentColor" strokeWidth="2.2" strokeLinejoin="round" />
          <path d="M4 7l8 4 8-4M12 11v10" stroke="currentColor" strokeWidth="2.2" strokeLinejoin="round" opacity="0.55" />
        </svg>
      </span>
      <span className="brand-name">Agentic ERP</span>
    </div>
  );
}

/** Product panel shown beside the form on wide screens. Illustrative, not live data. */
function AuthAside() {
  return (
    <aside className="auth-aside" aria-hidden="true">
      <div className="auth-aside-inner">
        <div className="auth-aside-eyebrow">
          <Icon name="sparkles" size={13} /> AI agents for finance and operations
        </div>
        <h2 className="auth-aside-title">Your ERP, run by agents.<br />Approved by you.</h2>
        <p className="auth-aside-sub">
          Agents reconcile, reorder and draft purchase orders on your live ledger. Every change waits for a human approval.
        </p>

        <div className="auth-preview">
          <div className="auth-preview-row">
            <span className="agent-avatar" style={{ width: 22, height: 22, borderRadius: 6 }}><Icon name="wallet" size={12} /></span>
            <span className="auth-preview-text"><b>Finance Agent</b> matched 128 bank lines</span>
            <span className="auth-pill ok">Done</span>
          </div>
          <div className="auth-preview-row">
            <span className="agent-avatar" style={{ width: 22, height: 22, borderRadius: 6 }}><Icon name="box" size={12} /></span>
            <span className="auth-preview-text"><b>Inventory Agent</b> flagged 3 SKUs below reorder point</span>
            <span className="auth-pill">Review</span>
          </div>
          <div className="auth-preview-row">
            <span className="agent-avatar" style={{ width: 22, height: 22, borderRadius: 6 }}><Icon name="truck" size={12} /></span>
            <span className="auth-preview-text"><b>Procurement Agent</b> drafted a purchase order</span>
            <span className="auth-pill warn">Needs approval</span>
          </div>
        </div>

        <ul className="auth-points">
          <li><Icon name="shield" size={14} /> Human-in-the-loop approvals on every write</li>
          <li><Icon name="list" size={14} /> Full audit trail of agent actions</li>
          <li><Icon name="lock" size={14} /> MFA and role-based access</li>
        </ul>
      </div>
    </aside>
  );
}

/** Frame of the pages that are shown before signing in. */
export function AuthCard({
  title,
  subtitle,
  children,
  footer,
}: {
  title: string;
  subtitle: string;
  children: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <div className="auth-shell">
      <div className="auth-main">
        <BrandMark />
        <div className="auth-form-wrap">
          <h1 className="auth-title">{title}</h1>
          <p className="auth-subtitle">{subtitle}</p>
          {children}
          {footer && <div className="auth-footer">{footer}</div>}
        </div>
        <div className="auth-legal">
          <a href="/terms">Terms</a>
          <span aria-hidden="true">·</span>
          <a href="/privacy">Privacy</a>
        </div>
      </div>
      <AuthAside />
    </div>
  );
}

export function AuthMessage({ kind, children }: { kind: "error" | "success"; children: ReactNode }) {
  return (
    <div role={kind === "error" ? "alert" : "status"} className={`auth-message ${kind}`}>
      <Icon name={kind === "error" ? "alert" : "check"} size={15} />
      <span>{children}</span>
    </div>
  );
}

type AuthFieldProps = Omit<InputHTMLAttributes<HTMLInputElement>, "onChange" | "value"> & {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  hint?: string;
};

export function AuthField({ id, label, onChange, hint, required = true, ...input }: AuthFieldProps) {
  return (
    <div className="ds-field">
      <label htmlFor={id} className="auth-label">{label}</label>
      <input id={id} required={required} className="ds-input auth-input" onChange={(e) => onChange(e.target.value)} {...input} />
      {hint && <span className="ds-hint">{hint}</span>}
    </div>
  );
}

export const authForm = { display: "flex", flexDirection: "column", gap: "14px" } as const;
export const authButton = { width: "100%", height: "40px", fontSize: "14px", fontWeight: 500, marginTop: "6px" } as const;
export const authLink = { color: "var(--accent)", fontWeight: 500, textDecoration: "none" } as const;
