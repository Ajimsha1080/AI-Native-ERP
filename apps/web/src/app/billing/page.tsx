"use client";

import { Button, Kpis, Loaded, Notice, Page, Panel, Status, Table, formatDate, useAction, useLoad } from "@/components/ui";
import { money } from "@/components/erp";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useConfirm } from "@/components/ds/ConfirmDialog";

interface Quotas {
  plan: string;
  subscription_status: string;
  in_grace_period: boolean;
  limits: { seats: number; token_budget_daily: number };
  tokens_used_today: number;
  seats_used: number;
}

interface Receipt {
  id: string;
  number: string;
  amount_paid: number;
  currency: string;
  status: string;
  created_at: string;
  hosted_url: string | null;
}

const PLANS = [
  { id: "pro", name: "Pro", text: "20 members, 500,000 AI tokens per day" },
  { id: "enterprise", name: "Enterprise", text: "1,000 members, 10,000,000 AI tokens per day" },
];

export default function BillingPage() {
  const { canPerform } = useAuth();
  const isAdmin = canPerform(["owner", "admin"]);
  const quotas = useLoad<Quotas>("/api/v1/billing/quotas");
  const confirm = useConfirm();
  const receipts = useLoad<Receipt[]>(isAdmin ? "/api/v1/billing/invoices" : null);
  const { busy, notice, run } = useAction();

  // Prices and payment details are shown by Stripe
  const openStripe = (path: string, body: object) =>
    run(async () => {
      const result = await apiClient.post(path, body);
      const url = result.url || result.checkout_url || result.portal_url;
      if (!url) throw new Error("Stripe did not return a page to open.");
      window.location.assign(url);
    }, "Opening Stripe...");
  const here = () => `${window.location.origin}/billing`;

  return (
    <Page title="Billing" subtitle="Plan and usage">
      <Notice notice={notice} />
      <Loaded state={quotas}>
        {(q) => (
          <>
            <Kpis items={[
              { label: "Plan", value: q.plan, delta: q.subscription_status.replaceAll("_", " ") },
              { label: "Members", value: `${q.seats_used} of ${q.limits.seats.toLocaleString()}` },
              { label: "AI tokens today", value: q.tokens_used_today.toLocaleString(), delta: `of ${q.limits.token_budget_daily.toLocaleString()}` },
            ]} />
            {q.in_grace_period && <p role="alert" className="text-sm" style={{ color: "var(--danger)" }}>The last payment failed. Update your payment method to keep your plan.</p>}
            {isAdmin && (
              <Panel title="Change plan" actions={q.plan !== "free" && <Button disabled={busy} onClick={() => openStripe("/api/v1/billing/portal", { return_url: here() })}>Payment method and receipts</Button>}>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: "16px" }}>
                  {PLANS.map((plan) => (
                    <div key={plan.id} style={{ border: "1px solid var(--border)", borderRadius: "8px", padding: "16px" }}>
                      <div className="font-semibold">{plan.name}</div>
                      <p className="text-sm text-dim">{plan.text}</p>
                      {q.plan === plan.id ? <Status value="active" /> : (
                        <Button primary disabled={busy} onClick={() => openStripe("/api/v1/billing/checkout", { plan: plan.id, success_url: here(), cancel_url: here() })}>Choose {plan.name}</Button>
                      )}
                    </div>
                  ))}
                </div>
                {q.plan !== "free" && (
                  <div style={{ marginTop: "16px" }}>
                    <Button danger disabled={busy} onClick={async () => {
                      if (await confirm({ title: "Cancel subscription?", description: "Your subscription will end at the end of the paid period.", confirmLabel: "Cancel subscription", danger: true })) run(() => apiClient.post("/api/v1/billing/cancel"), "The subscription ends with the paid period.");
                    }}>Cancel subscription</Button>
                  </div>
                )}
              </Panel>
            )}
          </>
        )}
      </Loaded>
      {isAdmin && (
        <Panel title="Receipts">
          <Loaded state={receipts}>
            {(list) => (
              <Table empty="No receipts yet." head={["Number", "Date", "Paid", "Status", "Document"]}
                rows={list.map((r) => ({
                  key: r.id,
                  cells: [r.number, formatDate(r.created_at), money(r.amount_paid, r.currency), <Status key="s" value={r.status} />, r.hosted_url ? <a key="u" href={r.hosted_url} target="_blank" rel="noreferrer">Open</a> : "—"],
                }))} />
            )}
          </Loaded>
        </Panel>
      )}
    </Page>
  );
}
