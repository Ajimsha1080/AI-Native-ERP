"use client";

import {
  useEffect,
  useId,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
} from "react";

/* ---------------- Button ---------------- */
export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "ghost" | "danger";
  size?: "sm" | "md" | "lg";
  loading?: boolean;
}

export function Button({
  variant = "secondary",
  size = "md",
  loading = false,
  disabled,
  className = "",
  children,
  type = "button",
  ...props
}: ButtonProps) {
  return (
    <button
      type={type}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={`ds-btn ds-btn-${variant} ds-btn-${size} ${className}`.trim()}
      {...props}
    >
      {loading ? "Loading..." : children}
    </button>
  );
}

/* ---------------- Input ---------------- */
export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  hint?: string;
  error?: string;
}

export function Input({ label, hint, error, id, className = "", ...props }: InputProps) {
  const autoId = useId();
  const inputId = id ?? autoId;
  const describedBy = error ? `${inputId}-err` : hint ? `${inputId}-hint` : undefined;
  return (
    <div className="ds-field">
      {label && (
        <label htmlFor={inputId} className="ds-label">
          {label}
        </label>
      )}
      <input
        id={inputId}
        aria-invalid={Boolean(error) || undefined}
        aria-describedby={describedBy}
        className={`ds-input ${className}`.trim()}
        {...props}
      />
      {error ? (
        <span id={`${inputId}-err`} role="alert" className="ds-error-text">
          {error}
        </span>
      ) : (
        hint && (
          <span id={`${inputId}-hint`} className="ds-hint">
            {hint}
          </span>
        )
      )}
    </div>
  );
}

/* ---------------- Select ---------------- */
export interface SelectOption {
  value: string;
  label: string;
}

export interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  label?: string;
  hint?: string;
  error?: string;
  options: SelectOption[];
}

export function Select({ label, hint, error, options, id, className = "", ...props }: SelectProps) {
  const autoId = useId();
  const selectId = id ?? autoId;
  const describedBy = error ? `${selectId}-err` : hint ? `${selectId}-hint` : undefined;
  return (
    <div className="ds-field">
      {label && (
        <label htmlFor={selectId} className="ds-label">
          {label}
        </label>
      )}
      <select
        id={selectId}
        aria-invalid={Boolean(error) || undefined}
        aria-describedby={describedBy}
        className={`ds-input ${className}`.trim()}
        {...props}
      >
        {options.map((opt) => (
          <option key={opt.value} value={opt.value}>
            {opt.label}
          </option>
        ))}
      </select>
      {error ? (
        <span id={`${selectId}-err`} role="alert" className="ds-error-text">
          {error}
        </span>
      ) : (
        hint && (
          <span id={`${selectId}-hint`} className="ds-hint">
            {hint}
          </span>
        )
      )}
    </div>
  );
}

/* ---------------- DatePicker ---------------- */
export function DatePicker(props: Omit<InputProps, "type">) {
  return <Input type="date" {...props} />;
}

/* ---------------- Money ---------------- */
export interface MoneyProps {
  amount: string | number;
  currency: string;
  locale?: string;
  className?: string;
}

export function Money({ amount, currency, locale, className = "" }: MoneyProps) {
  const num = Number(amount);
  let formatted = `${amount} ${currency}`;
  if (Number.isFinite(num)) {
    try {
      formatted = new Intl.NumberFormat(locale, {
        style: "currency",
        currency: currency.toUpperCase(),
      }).format(num);
    } catch {
      formatted = `${num.toFixed(2)} ${currency.toUpperCase()}`;
    }
  }
  return <span className={`ds-money ${className}`.trim()}>{formatted}</span>;
}

/* ---------------- Badge ---------------- */
export type BadgeTone = "neutral" | "accent" | "success" | "warning" | "danger";

const BADGE_SYMBOL: Record<BadgeTone, string> = {
  neutral: "•",
  accent: "◆",
  success: "✓",
  warning: "!",
  danger: "✕",
};

export interface BadgeProps {
  tone?: BadgeTone;
  children: ReactNode;
  showSymbol?: boolean;
}

export function Badge({ tone = "neutral", children, showSymbol = true }: BadgeProps) {
  return (
    <span className={`ds-badge ds-badge-${tone}`}>
      {showSymbol && <span aria-hidden="true">{BADGE_SYMBOL[tone]}</span>}
      {children}
    </span>
  );
}

/* ---------------- Card ---------------- */
export interface CardProps {
  title?: string;
  description?: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}

export function Card({ title, description, actions, children, className = "" }: CardProps) {
  return (
    <section className={`ds-card ${className}`.trim()}>
      {(title || description || actions) && (
        <div className="ds-card-header">
          <div>
            {title && <h2 className="ds-card-title">{title}</h2>}
            {description && <p className="ds-card-desc">{description}</p>}
          </div>
          {actions && <div className="flex items-center gap-2">{actions}</div>}
        </div>
      )}
      <div className="ds-card-body">{children}</div>
    </section>
  );
}

/* ---------------- Table ---------------- */
export interface TableColumn {
  key: string;
  label: string;
  align?: "left" | "right";
}

export interface TableRowData {
  key: string;
  cells: ReactNode[];
}

export interface TableProps {
  columns: TableColumn[];
  rows: TableRowData[];
  emptyMessage?: string;
  caption?: string;
}

export function Table({ columns, rows, emptyMessage = "No records found.", caption }: TableProps) {
  return (
    <div className="table-wrapper">
      <table>
        {caption && <caption className="text-xs text-faint" style={{ padding: "8px 12px", textAlign: "left" }}>{caption}</caption>}
        <thead>
          <tr>
            {columns.map((col) => (
              <th key={col.key} style={col.align === "right" ? { textAlign: "right" } : undefined}>
                {col.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td colSpan={columns.length} style={{ textAlign: "center", padding: "32px 16px", color: "var(--text-faint)" }}>
                {emptyMessage}
              </td>
            </tr>
          ) : (
            rows.map((row) => (
              <tr key={row.key}>
                {row.cells.map((cell, idx) => (
                  <td
                    key={columns[idx]?.key ?? idx}
                    className={columns[idx]?.align === "right" ? "num" : undefined}
                  >
                    {cell}
                  </td>
                ))}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}

/* ---------------- Tabs ---------------- */
export interface TabItem {
  id: string;
  label: string;
  count?: number;
}

export interface TabsProps {
  tabs: TabItem[];
  activeId: string;
  onChange: (id: string) => void;
  ariaLabel?: string;
}

export function Tabs({ tabs, activeId, onChange, ariaLabel = "Sections" }: TabsProps) {
  return (
    <div className="ds-tabs" role="tablist" aria-label={ariaLabel}>
      {tabs.map((tab) => {
        const selected = tab.id === activeId;
        return (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={selected}
            className="ds-tab"
            onClick={() => onChange(tab.id)}
          >
            {tab.label}
            {typeof tab.count === "number" && (
              <span className="text-xs text-faint" style={{ marginLeft: "6px" }}>
                ({tab.count})
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

/* ---------------- Dialog ---------------- */
export interface DialogProps {
  open: boolean;
  title: string;
  description?: string;
  onClose: () => void;
  footer?: ReactNode;
  children: ReactNode;
}

export function Dialog({ open, title, description, onClose, footer, children }: DialogProps) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="ds-overlay" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="ds-dialog"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="ds-card-header">
          <div>
            <h2 className="ds-card-title">{title}</h2>
            {description && <p className="ds-card-desc">{description}</p>}
          </div>
          <Button variant="ghost" size="sm" onClick={onClose} aria-label="Close dialog">
            ✕
          </Button>
        </div>
        <div className="ds-card-body">{children}</div>
        {footer && (
          <div className="ds-card-header" style={{ borderTop: "1px solid var(--border-soft)", borderBottom: "none", justifyContent: "flex-end" }}>
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}

/* ---------------- Drawer ---------------- */
export interface DrawerProps {
  open: boolean;
  title: string;
  subtitle?: string;
  onClose: () => void;
  footer?: ReactNode;
  children: ReactNode;
}

export function Drawer({ open, title, subtitle, onClose, footer, children }: DrawerProps) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="ds-drawer-overlay" onClick={onClose}>
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="ds-drawer"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="ds-card-header">
          <div>
            <h2 className="ds-card-title">{title}</h2>
            {subtitle && <p className="ds-card-desc">{subtitle}</p>}
          </div>
          <Button variant="ghost" size="sm" onClick={onClose} aria-label="Close drawer">
            ✕
          </Button>
        </div>
        <div className="ds-card-body" style={{ flex: 1 }}>
          {children}
        </div>
        {footer && (
          <div className="ds-card-header" style={{ borderTop: "1px solid var(--border-soft)", borderBottom: "none", justifyContent: "flex-end" }}>
            {footer}
          </div>
        )}
      </aside>
    </div>
  );
}

/* ---------------- Toast ---------------- */
export interface ToastProps {
  tone?: "neutral" | "success" | "warning" | "danger";
  message: string;
  onDismiss?: () => void;
}

export function Toast({ tone = "neutral", message, onDismiss }: ToastProps) {
  const role = tone === "danger" ? "alert" : "status";
  return (
    <div role={role} className={`ds-toast ds-toast-${tone}`}>
      <span>{message}</span>
      {onDismiss && (
        <Button variant="ghost" size="sm" onClick={onDismiss} aria-label="Dismiss notification">
          ✕
        </Button>
      )}
    </div>
  );
}

/* ---------------- Tooltip ---------------- */
export interface TooltipProps {
  content: string;
  children: ReactNode;
}

export function Tooltip({ content, children }: TooltipProps) {
  const id = useId();
  return (
    <span className="ds-tooltip-wrap" aria-describedby={id}>
      {children}
      <span id={id} role="tooltip" className="ds-tooltip-bubble">
        {content}
      </span>
    </span>
  );
}

/* ---------------- Skeleton ---------------- */
export interface SkeletonProps {
  height?: number | string;
  width?: number | string;
}

export function Skeleton({ height = 16, width = "100%" }: SkeletonProps) {
  return <div className="skeleton" style={{ height, width }} aria-hidden="true" />;
}

/* ---------------- EmptyState ---------------- */
export interface EmptyStateProps {
  title: string;
  description: string;
  action?: ReactNode;
}

export function EmptyState({ title, description, action }: EmptyStateProps) {
  return (
    <div className="ds-state-box">
      <h3 style={{ fontSize: "var(--text-base)", fontWeight: 600 }}>{title}</h3>
      <p className="text-sm text-dim" style={{ maxWidth: "420px" }}>
        {description}
      </p>
      {action && <div style={{ marginTop: "var(--space-2)" }}>{action}</div>}
    </div>
  );
}

/* ---------------- ErrorState ---------------- */
export interface ErrorStateProps {
  title?: string;
  message: string;
  onRetry?: () => void;
}

export function ErrorState({ title = "Could not load data", message, onRetry }: ErrorStateProps) {
  return (
    <div role="alert" className="ds-state-box ds-state-error">
      <h3 style={{ fontSize: "var(--text-base)", fontWeight: 600, color: "var(--danger)" }}>{title}</h3>
      <p className="text-sm" style={{ color: "var(--danger)", maxWidth: "480px" }}>
        {message}
      </p>
      {onRetry && (
        <div style={{ marginTop: "var(--space-2)" }}>
          <Button variant="secondary" size="sm" onClick={onRetry}>
            Try again
          </Button>
        </div>
      )}
    </div>
  );
}

/* ---------------- PageHeader ---------------- */
export interface PageHeaderProps {
  breadcrumbs?: string[];
  title: string;
  subtitle?: string;
  actions?: ReactNode;
}

export function PageHeader({ breadcrumbs, title, subtitle, actions }: PageHeaderProps) {
  return (
    <header className="ds-page-header">
      <div>
        {breadcrumbs && breadcrumbs.length > 0 && (
          <nav aria-label="Breadcrumb" className="ds-breadcrumbs">
            {breadcrumbs.map((crumb, idx) => (
              <span key={`${crumb}-${idx}`}>
                {idx > 0 && <span aria-hidden="true"> / </span>}
                {crumb}
              </span>
            ))}
          </nav>
        )}
        <h1 className="ds-page-title">{title}</h1>
        {subtitle && <p className="ds-page-subtitle">{subtitle}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </header>
  );
}

/* ---------------- Stat ---------------- */
export interface StatProps {
  label: string;
  value: ReactNode;
  meta?: string;
  tone?: "neutral" | "success" | "warning" | "danger";
}

export function Stat({ label, value, meta, tone = "neutral" }: StatProps) {
  const metaColor =
    tone === "success"
      ? "var(--success)"
      : tone === "warning"
        ? "var(--warning)"
        : tone === "danger"
          ? "var(--danger)"
          : "var(--text-dim)";
  return (
    <div className="ds-stat">
      <div className="ds-stat-label">{label}</div>
      <div className="ds-stat-value">{value}</div>
      {meta && (
        <div className="ds-stat-meta" style={{ color: metaColor }}>
          {meta}
        </div>
      )}
    </div>
  );
}
