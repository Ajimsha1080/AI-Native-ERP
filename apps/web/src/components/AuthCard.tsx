import type { ReactNode } from "react";

/** Frame of the pages that are shown before signing in. */
export function AuthCard({ title, subtitle, children }: { title: string; subtitle: string; children: ReactNode }) {
  return (
    <div style={{ minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center", background: "var(--bg)", padding: "24px" }}>
      <div className="panel" style={{ width: "100%", maxWidth: "440px", padding: "36px", borderRadius: "16px", boxShadow: "0 20px 40px rgba(0,0,0,0.15)" }}>
        <div style={{ textAlign: "center", marginBottom: "28px" }}>
          <h1 style={{ fontSize: "22px", fontWeight: 700, margin: "0 0 6px 0" }}>{title}</h1>
          <p style={{ fontSize: "13px", color: "var(--text-dim)", margin: 0 }}>{subtitle}</p>
        </div>
        {children}
      </div>
    </div>
  );
}

export function AuthMessage({ kind, children }: { kind: "error" | "success"; children: ReactNode }) {
  const color = kind === "error" ? "var(--danger)" : "var(--verified)";
  return (
    <div role={kind === "error" ? "alert" : "status"} style={{ border: `1px solid ${color}`, color, padding: "12px 14px", borderRadius: "8px", fontSize: "13px", marginBottom: "20px" }}>
      {children}
    </div>
  );
}

export function AuthField(props: { id: string; label: string; type: string; value: string; onChange: (value: string) => void; autoComplete?: string; minLength?: number }) {
  const { id, label, onChange, ...input } = props;
  return (
    <div>
      <label htmlFor={id} style={{ display: "block", fontSize: "12px", fontWeight: 600, color: "var(--text-faint)", textTransform: "uppercase", marginBottom: "6px" }}>
        {label}
      </label>
      <input
        id={id}
        required
        className="ai-cmd-input"
        style={{ width: "100%", padding: "12px 14px", fontSize: "14px", borderRadius: "8px" }}
        onChange={(e) => onChange(e.target.value)}
        {...input}
      />
    </div>
  );
}

export const authForm = { display: "flex", flexDirection: "column", gap: "16px" } as const;
export const authButton = { width: "100%", padding: "12px", fontSize: "14px", fontWeight: 600, background: "var(--ai-core)" } as const;
export const authLink = { color: "var(--ai-core)", fontWeight: 600, textDecoration: "none" } as const;
