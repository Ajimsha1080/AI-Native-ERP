"use client";

import { useState } from "react";
import { Button, Labeled, Loaded, Modal, Notice, Page, Panel, Status, Table, formStyle, formatDate, inputStyle, useAction, useLoad } from "@/components/ui";
import { Latest, formValues, money, today } from "@/components/erp";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";

interface Invoice {
  id: string;
  invoice_number: string;
  issue_date: string;
  due_date: string;
  status: string;
  customer_id: string | null;
  total_amount: string;
  tax_amount: string;
  currency: string;
  payments: { amount: string }[];
}

interface Account {
  id: string;
  code: string;
  name: string;
  account_type: string;
  currency: string;
}

interface Entry {
  id: string;
  entry_date: string;
  description: string;
  reference: string | null;
  status: string;
  reversal_of_id: string | null;
  lines: { id: string; account_id: string; debit: string; credit: string }[];
}

interface Line {
  account_id: string;
  code: string;
  name: string;
  amount: string;
}

const TABS = { invoices: "Invoices", reports: "Financial statements", ledger: "General ledger" } as const;
type Tab = keyof typeof TABS;

export default function FinancePage() {
  const [tab, setTab] = useState<Tab>("invoices");
  return (
    <Page title="Finance" subtitle="Invoices, ledger and statements">
      <div style={{ display: "flex", gap: "8px" }}>
        {(Object.keys(TABS) as Tab[]).map((key) => <Button key={key} primary={tab === key} onClick={() => setTab(key)}>{TABS[key]}</Button>)}
      </div>
      {tab === "invoices" && <Invoices />}
      {tab === "reports" && <Reports />}
      {tab === "ledger" && <Ledger />}
    </Page>
  );
}

const open = (invoice: Invoice) => Number(invoice.total_amount) - invoice.payments.reduce((sum, p) => sum + Number(p.amount), 0);

function Invoices() {
  const { canPerform } = useAuth();
  const canEdit = canPerform(["owner", "admin", "manager"]);
  const state = useLoad<Invoice[]>("/api/v1/sales/invoices?page_size=100");
  const customers = useLoad<{ id: string; name: string }[]>("/api/v1/sales/customers?page_size=100");
  const { busy, notice, run } = useAction();
  const [creating, setCreating] = useState(false);
  const [paying, setPaying] = useState<Invoice | null>(null);
  const [lines, setLines] = useState([1]);

  const change = async (action: () => Promise<unknown>, text: string) => {
    const done = await run(action, text);
    if (done) state.reload();
    return done;
  };
  const create = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const { invoice_number, issue_date, due_date, currency, customer_id, ...values } = formValues(e.currentTarget);
    const body = {
      invoice_number, issue_date, due_date, currency, customer_id,
      lines: lines.map((n) => ({
        description: values[`description-${n}`], quantity: values[`quantity-${n}`],
        unit_price: values[`price-${n}`], tax_rate: values[`tax-${n}`] || "0",
      })),
    };
    if (await change(() => apiClient.post("/api/v1/sales/invoices", body), "The draft was created. Send it to book it in the ledger.")) {
      setCreating(false);
      setLines([1]);
    }
  };
  const pay = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const body = { invoice_id: paying?.id, ...formValues(e.currentTarget) };
    if (await change(() => apiClient.post("/api/v1/sales/payments", body), "The payment was recorded.")) setPaying(null);
  };
  const customerName = (id: string | null) => customers.data?.find((c) => c.id === id)?.name || "—";

  return (
    <>
      <Notice notice={notice} />
      <Panel title="Invoices" actions={canEdit && <Button primary onClick={() => setCreating(true)}>New invoice</Button>}>
        <Loaded state={state}>
          {(invoices) => (
            <>
              <Table
                empty="No invoices yet."
                head={["Number", "Customer", "Issued", "Due", "Total", "Tax", "Open", "Status", ...(canEdit ? ["Actions"] : [])]}
                rows={invoices.map((i) => ({
                  key: i.id,
                  cells: [
                    <span key="n" className="mono">{i.invoice_number}</span>, customerName(i.customer_id), formatDate(i.issue_date), formatDate(i.due_date),
                    money(i.total_amount, i.currency), money(i.tax_amount, i.currency), i.status === "void" ? "—" : money(open(i), i.currency), <Status key="s" value={i.status} />,
                    ...(canEdit ? [
                      <div key="x" style={{ display: "flex", gap: "6px" }}>
                        <a href={`/api/v1/sales/invoices/${i.id}/pdf`} target="_blank" rel="noreferrer" className="btn btn-secondary text-xs" style={{ padding: "4px 8px", textDecoration: "none" }}>PDF</a>
                        {i.status === "draft" && <Button small disabled={busy} onClick={() => change(() => apiClient.post(`/api/v1/sales/invoices/${i.id}/send`), "The invoice is booked as sent.")}>Mark as sent</Button>}
                        {!["paid", "void"].includes(i.status) && <Button small disabled={busy} onClick={() => setPaying(i)}>Record payment</Button>}
                        {!["paid", "void"].includes(i.status) && i.payments.length === 0 && (
                          <Button small danger disabled={busy} onClick={() => {
                            if (window.confirm(`Void invoice ${i.invoice_number}? This cannot be undone.`)) change(() => apiClient.post(`/api/v1/sales/invoices/${i.id}/void`), "The invoice is void.");
                          }}>Void</Button>
                        )}
                      </div>,
                    ] : []),
                  ],
                }))}
              />
              <Latest count={invoices.length} />
            </>
          )}
        </Loaded>
      </Panel>
      {creating && (
        <Modal wide title="New invoice" onClose={() => setCreating(false)}>
          <form onSubmit={create} style={formStyle}>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "12px" }}>
              <Labeled label="Number"><input name="invoice_number" required maxLength={100} style={inputStyle} /></Labeled>
              <Labeled label="Customer">
                <select name="customer_id" required style={inputStyle}>
                  <option value="">Choose...</option>
                  {customers.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                </select>
              </Labeled>
              <Labeled label="Issued"><input name="issue_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
              <Labeled label="Due"><input name="due_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
              <Labeled label="Currency"><input name="currency" required pattern="[A-Z]{3}" defaultValue="USD" style={inputStyle} /></Labeled>
            </div>
            {lines.map((n) => (
              <div key={n} style={{ display: "grid", gridTemplateColumns: "3fr 1fr 1fr 1fr auto", gap: "8px", alignItems: "end" }}>
                <Labeled label="Description"><input name={`description-${n}`} required style={inputStyle} /></Labeled>
                <Labeled label="Quantity"><input name={`quantity-${n}`} type="number" min="0.0001" step="any" required defaultValue="1" style={inputStyle} /></Labeled>
                <Labeled label="Unit price"><input name={`price-${n}`} type="number" min="0" step="any" required style={inputStyle} /></Labeled>
                <Labeled label="Tax %"><input name={`tax-${n}`} type="number" min="0" max="100" step="any" defaultValue="0" style={inputStyle} /></Labeled>
                <Button aria-label="Remove line" disabled={lines.length === 1} onClick={() => setLines(lines.filter((l) => l !== n))}>✕</Button>
              </div>
            ))}
            <div><Button onClick={() => setLines([...lines, Math.max(...lines) + 1])}>Add line</Button></div>
            <Notice notice={notice} />
            <Button primary type="submit" disabled={busy}>Create draft</Button>
          </form>
        </Modal>
      )}
      {paying && (
        <Modal title={`Payment for ${paying.invoice_number}`} onClose={() => setPaying(null)}>
          <form onSubmit={pay} style={formStyle}>
            <Labeled label={`Amount (${paying.currency})`}><input name="amount" type="number" min="0.01" step="0.01" required defaultValue={open(paying).toFixed(2)} style={inputStyle} /></Labeled>
            <Labeled label="Date"><input name="payment_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
            <Labeled label="Method">
              <select name="method" style={inputStyle}>
                <option value="wire_transfer">Bank transfer</option><option value="card">Card</option><option value="cash">Cash</option><option value="check">Check</option>
              </select>
            </Labeled>
            <Labeled label="Reference (optional)"><input name="reference" maxLength={255} style={inputStyle} /></Labeled>
            <Notice notice={notice} />
            <Button primary type="submit" disabled={busy}>Record payment</Button>
          </form>
        </Modal>
      )}
    </>
  );
}

interface Income { currency: string; revenue: Line[]; expenses: Line[]; total_revenue: string; total_expenses: string; net_income: string }
interface Sheet { currency: string; assets: Line[]; liabilities: Line[]; equity: Line[]; accumulated_earnings: string; total_assets: string; total_liabilities: string; total_equity: string }

function Statement({ groups, currency }: { groups: [string, Line[], string][]; currency: string }) {
  return (
    <div className="table-wrapper">
      <table>
        <tbody>
          {groups.map(([title, lines, total]) => [
            ...lines.map((l) => <tr key={l.account_id}><td className="mono">{l.code}</td><td>{l.name}</td><td>{money(l.amount, currency)}</td></tr>),
            <tr key={title}><td /><td className="font-semibold">{title}</td><td className="font-semibold">{money(total, currency)}</td></tr>,
          ])}
        </tbody>
      </table>
    </div>
  );
}

function Reports() {
  const [range, setRange] = useState({ start: `${today().slice(0, 4)}-01-01`, end: today() });
  const income = useLoad<Income[]>(`/api/v1/accounting/income-statement?start=${range.start}&end=${range.end}`);
  const sheet = useLoad<Sheet[]>(`/api/v1/accounting/balance-sheet?as_of=${range.end}`);
  return (
    <>
      <Panel>
        <div style={{ display: "flex", gap: "12px", maxWidth: "420px" }}>
          <Labeled label="From"><input type="date" required max={range.end} value={range.start} onChange={(e) => e.target.value && setRange({ ...range, start: e.target.value })} style={inputStyle} /></Labeled>
          <Labeled label="To"><input type="date" required min={range.start} value={range.end} onChange={(e) => e.target.value && setRange({ ...range, end: e.target.value })} style={inputStyle} /></Labeled>
        </div>
        <p className="text-xs text-dim" style={{ marginTop: "12px" }}>From posted ledger entries. Each currency has its own statement; amounts are not converted.</p>
      </Panel>
      <Loaded state={income}>
        {(statements) => statements.length === 0 ? <Panel title="Income statement"><p className="text-sm text-dim">No posted entries in this period.</p></Panel> : (
          <>{statements.map((s) => (
            <Panel key={s.currency} title={`Income statement (${s.currency})`}>
              <Statement currency={s.currency} groups={[["Revenue", s.revenue, s.total_revenue], ["Expenses", s.expenses, s.total_expenses], ["Net income", [], s.net_income]]} />
            </Panel>
          ))}</>
        )}
      </Loaded>
      <Loaded state={sheet}>
        {(statements) => (
          <>{statements.map((s) => (
            <Panel key={s.currency} title={`Balance sheet (${s.currency})`}>
              <Statement currency={s.currency} groups={[
                ["Assets", s.assets, s.total_assets], ["Liabilities", s.liabilities, s.total_liabilities],
                ["Accumulated earnings", [], s.accumulated_earnings], ["Equity including earnings", s.equity, s.total_equity],
              ]} />
            </Panel>
          ))}</>
        )}
      </Loaded>
    </>
  );
}

function Ledger() {
  const { canPerform } = useAuth();
  const canEdit = canPerform(["owner", "admin", "manager"]);
  const accounts = useLoad<Account[]>("/api/v1/accounting/accounts?page_size=100");
  const entries = useLoad<Entry[]>("/api/v1/accounting/journal-entries?page_size=100");
  const { busy, notice, run } = useAction();
  const [form, setForm] = useState<"account" | "entry" | "close" | null>(null);
  const [lines, setLines] = useState([1, 2]);

  const submit = async (action: () => Promise<unknown>, text: string) => {
    if (await run(action, text)) {
      setForm(null);
      accounts.reload();
      entries.reload();
    }
  };
  const save = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const values = formValues(e.currentTarget);
    if (form === "account") return submit(() => apiClient.post("/api/v1/accounting/accounts", values), "The account was created.");
    if (form === "close") return submit(() => apiClient.post("/api/v1/accounting/close", { through: values.through || null }), values.through ? "The period is closed." : "All periods are open.");
    const { entry_date, description, reference } = values;
    return submit(() => apiClient.post("/api/v1/accounting/journal-entries", {
      entry_date, description, reference,
      lines: lines.map((n) => ({ account_id: values[`account-${n}`], debit: values[`debit-${n}`] || "0", credit: values[`credit-${n}`] || "0" })),
    }), "The draft entry was created.");
  };
  const account = (id: string) => accounts.data?.find((a) => a.id === id);
  const reversed = new Set(entries.data?.map((e) => e.reversal_of_id));

  return (
    <>
      <Notice notice={notice} />
      <Panel title="Accounts" actions={canEdit && (
        <div style={{ display: "flex", gap: "8px" }}>
          {canPerform(["owner", "admin"]) && <Button onClick={() => setForm("close")}>Close period</Button>}
          <Button onClick={() => setForm("account")}>New account</Button>
        </div>
      )}>
        <Loaded state={accounts}>
          {(list) => <Table empty="Accounts appear with the first posting, or create your own." head={["Code", "Name", "Type", "Currency"]}
            rows={list.map((a) => ({ key: a.id, cells: [<span key="c" className="mono">{a.code}</span>, a.name, a.account_type, a.currency] }))} />}
        </Loaded>
      </Panel>
      <Panel title="Journal entries" actions={canEdit && <Button primary onClick={() => setForm("entry")}>New entry</Button>}>
        <Loaded state={entries}>
          {(list) => (
            <>
              <Table
                empty="No entries yet."
                head={["Date", "Description", "Lines", "Status", ...(canEdit ? ["Actions"] : [])]}
                rows={list.map((e) => ({
                  key: e.id,
                  cells: [
                    formatDate(e.entry_date), e.description,
                    <div key="l" className="text-xs">{e.lines.map((l) => (
                      <div key={l.id}>{account(l.account_id)?.name || "Account"}: {Number(l.debit) ? `debit ${money(l.debit, account(l.account_id)?.currency || "USD")}` : `credit ${money(l.credit, account(l.account_id)?.currency || "USD")}`}</div>
                    ))}</div>,
                    <Status key="s" value={reversed.has(e.id) ? "reversed" : e.status} />,
                    ...(canEdit ? [
                      e.status === "draft"
                        ? <Button key="p" small disabled={busy} onClick={() => submit(() => apiClient.post(`/api/v1/accounting/journal-entries/${e.id}/post`), "The entry is posted.")}>Post</Button>
                        : e.status === "posted" && !e.reversal_of_id && !reversed.has(e.id) && !e.reference?.includes(":")
                          ? <Button key="r" small danger disabled={busy} onClick={() => {
                              if (window.confirm("Post a reversing entry dated today?")) submit(() => apiClient.post(`/api/v1/accounting/journal-entries/${e.id}/reverse`, { entry_date: today() }), "The entry is reversed.");
                            }}>Reverse</Button>
                          : "—",
                    ] : []),
                  ],
                }))}
              />
              <Latest count={list.length} />
            </>
          )}
        </Loaded>
      </Panel>
      {form && (
        <Modal wide={form === "entry"} title={{ account: "New account", entry: "New journal entry", close: "Close period" }[form]} onClose={() => setForm(null)}>
          <form onSubmit={save} style={formStyle}>
            {form === "account" && (
              <>
                <Labeled label="Code"><input name="code" required maxLength={50} style={inputStyle} /></Labeled>
                <Labeled label="Name"><input name="name" required maxLength={255} style={inputStyle} /></Labeled>
                <Labeled label="Type"><select name="account_type" style={inputStyle}>{["asset", "liability", "equity", "revenue", "expense"].map((t) => <option key={t}>{t}</option>)}</select></Labeled>
                <Labeled label="Currency"><input name="currency" required pattern="[A-Z]{3}" defaultValue="USD" style={inputStyle} /></Labeled>
              </>
            )}
            {form === "close" && (
              <Labeled label="Last closed day" hint="Nothing can be posted on or before this day. Leave it empty to open all periods.">
                <input name="through" type="date" max={today()} style={inputStyle} />
              </Labeled>
            )}
            {form === "entry" && (
              <>
                <Labeled label="Date"><input name="entry_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
                <Labeled label="Description"><input name="description" required style={inputStyle} /></Labeled>
                {lines.map((n) => (
                  <div key={n} style={{ display: "grid", gridTemplateColumns: "3fr 1fr 1fr", gap: "8px" }}>
                    <select name={`account-${n}`} aria-label="Account" required style={inputStyle}>
                      <option value="">Account...</option>
                      {accounts.data?.map((a) => <option key={a.id} value={a.id}>{a.code} · {a.name}</option>)}
                    </select>
                    <input name={`debit-${n}`} aria-label="Debit" placeholder="Debit" type="number" min="0" step="0.01" style={inputStyle} />
                    <input name={`credit-${n}`} aria-label="Credit" placeholder="Credit" type="number" min="0" step="0.01" style={inputStyle} />
                  </div>
                ))}
                <div><Button onClick={() => setLines([...lines, lines.length + 1])}>Add line</Button></div>
              </>
            )}
            <Notice notice={notice} />
            <Button primary type="submit" disabled={busy}>Save</Button>
          </form>
        </Modal>
      )}
    </>
  );
}
