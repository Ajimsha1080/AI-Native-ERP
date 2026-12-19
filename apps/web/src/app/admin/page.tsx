"use client";

import Link from "next/link";
import { Kpis, Loaded, Page, Panel, Status, useLoad } from "@/components/ui";
import { useAuth } from "@/lib/auth-context";

interface Ready {
  status: string;
  database?: string;
  version?: string;
}

interface Quotas {
  plan: string;
  seats_used: number;
  limits: { seats: number; token_budget_daily: number };
  tokens_used_today: number;
}

const LINKS = [
  ["/settings", "Workspace and members", "Name, approval limit, roles, departments, data export"],
  ["/security", "Permissions", "What people and agents may do"],
  ["/audit", "Audit log", "Who did what, and when"],
  ["/billing", "Billing", "Plan, usage and receipts"],
];

export default function AdminPage() {
  const { canPerform } = useAuth();
  const ready = useLoad<Ready>("/api/ready");
  const quotas = useLoad<Quotas>("/api/v1/billing/quotas");
  return (
    <Page title="Administration" subtitle="State of this workspace">
      <Panel title="Service">
        <Loaded state={ready}>
          {(r) => <p className="text-sm">API <Status value={r.status} /> · Database <Status value={r.database || "unknown"} />{r.version && <> · Version {r.version}</>}</p>}
        </Loaded>
      </Panel>
      <Loaded state={quotas}>
        {(q) => (
          <Kpis items={[
            { label: "Plan", value: q.plan },
            { label: "Members", value: `${q.seats_used} of ${q.limits.seats.toLocaleString()}` },
            { label: "AI tokens today", value: q.tokens_used_today.toLocaleString(), delta: `of ${q.limits.token_budget_daily.toLocaleString()}` },
          ]} />
        )}
      </Loaded>
      {canPerform(["owner", "admin"]) && (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: "16px" }}>
          {LINKS.map(([href, title, text]) => (
            <Link key={href} href={href} className="panel" style={{ padding: "20px", borderRadius: "12px", textDecoration: "none", color: "inherit" }}>
              <div className="font-semibold">{title}</div>
              <div className="text-xs text-dim">{text}</div>
            </Link>
          ))}
        </div>
      )}
    </Page>
  );
}
