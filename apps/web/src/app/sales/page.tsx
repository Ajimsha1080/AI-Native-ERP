"use client";

import { useState } from "react";
import { Button, Labeled, Loaded, Modal, Notice, Page, Panel, Status, Table, formStyle, formatDate, inputStyle, useAction, useLoad } from "@/components/ui";
import { Latest, OrderLines, formValues, money, newLine, quantity, today, type Product, type Warehouse } from "@/components/erp";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useConfirm } from "@/components/ds/ConfirmDialog";

interface Customer {
  id: string;
  name: string;
  email: string | null;
  phone: string | null;
  currency: string;
  is_active?: number;
}

interface SalesOrder {
  id: string;
  customer_id: string;
  order_number: string;
  order_date: string;
  status: string;
  currency: string;
  lines: { id: string; product_id: string; quantity: string; quantity_shipped?: string; line_total: string }[];
}

interface CreditNote {
  id: string;
  credit_note_number: string;
  invoice_id: string | null;
  customer_id: string;
  issue_date: string;
  status: string;
  total_amount: string;
  currency: string;
  refunds?: { id: string; amount: string }[];
}

interface ArAging {
  as_of: string;
  by_currency: Record<string, Record<string, string>>;
  items: { invoice_id: string; invoice_number: string; customer_name: string | null; due_date: string; currency: string; outstanding: string; bucket: string; days_past_due: number }[];
}

type Form =
  | { kind: "customer" }
  | { kind: "edit_customer"; customer: Customer }
  | { kind: "order" }
  | { kind: "ship"; order: SalesOrder }
  | { kind: "return"; order: SalesOrder }
  | { kind: "refund"; creditNote: CreditNote };

export default function SalesPage() {
  const { canPerform } = useAuth();
  const canEdit = canPerform(["owner", "admin", "manager"]);
  const orders = useLoad<SalesOrder[]>("/api/v1/sales/orders?page_size=100");
  const customers = useLoad<Customer[]>("/api/v1/sales/customers?page_size=100");
  const creditNotes = useLoad<CreditNote[]>("/api/v1/sales/credit-notes?page_size=100");
  const arAging = useLoad<ArAging>("/api/v1/sales/aging");
  const products = useLoad<Product[]>("/api/v1/inventory/products?page_size=100");
  const warehouses = useLoad<Warehouse[]>("/api/v1/inventory/warehouses");
  const { busy, notice, run } = useAction();
  const confirm = useConfirm();
  const [form, setForm] = useState<Form | null>(null);
  const [lines, setLines] = useState(() => [newLine()]);
  const [pendingNotice, setPendingNotice] = useState<string | null>(null);

  const change = async (action: () => Promise<unknown>, text: string) => {
    setPendingNotice(null);
    if (await run(action, text)) {
      setForm(null);
      orders.reload();
      customers.reload();
      creditNotes.reload();
      arAging.reload();
    }
  };
  const step = (order: SalesOrder, name: string, text: string, body?: object) => change(() => apiClient.post(`/api/v1/sales/orders/${order.id}/${name}`, body), text);
  const save = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!form) return;
    const values = formValues(e.currentTarget);
    if (form.kind === "customer") return change(() => apiClient.post("/api/v1/sales/customers", values), "The customer was created.");
    if (form.kind === "edit_customer") return change(() => apiClient.patch(`/api/v1/sales/customers/${form.customer.id}`, values), "The customer was updated.");
    if (form.kind === "refund") {
      return (async () => {
        setPendingNotice(null);
        const res = (await apiClient.post("/api/v1/sales/refunds", {
          credit_note_id: form.creditNote.id,
          amount: values.amount,
          refund_date: values.refund_date,
          method: values.method,
          reference: values.reference || undefined,
          notes: values.notes || undefined,
        })) as { action_id?: string; detail?: string } | null;
        setForm(null);
        if (res && res.action_id) {
          setPendingNotice(`Waiting for second-person approval: ${res.detail || `Approval #${res.action_id}`}`);
        } else {
          setPendingNotice("The refund was recorded.");
        }
        creditNotes.reload();
        arAging.reload();
      })();
    }
    if (form.kind === "ship") {
      const shipLines = form.order.lines
        .filter((l) => Number(values[`line-${l.id}`]) > 0)
        .map((l) => ({ order_line_id: l.id, quantity: values[`line-${l.id}`] }));
      return step(form.order, "ship", "The goods left the stock.", { warehouse_id: values.warehouse_id, lines: shipLines });
    }
    if (form.kind === "return") {
      const retLines = form.order.lines
        .filter((l) => Number(values[`line-${l.id}`]) > 0)
        .map((l) => ({ sales_order_line_id: l.id, quantity: values[`line-${l.id}`] }));
      return change(() => apiClient.post("/api/v1/sales/returns", {
        sales_order_id: form.order.id,
        warehouse_id: values.warehouse_id,
        return_number: values.return_number,
        return_date: values.return_date,
        reason: values.reason,
        lines: retLines,
      }), "The customer return was recorded.");
    }
    const body = {
      ...values,
      currency: customers.data?.find((c) => c.id === values.customer_id)?.currency,
      lines: lines.map((l) => ({ product_id: l.product_id, quantity: l.quantity, unit_price: l.price })),
    };
    return change(() => apiClient.post("/api/v1/sales/orders", body), "The draft order was created.");
  };
  const productName = (id: string) => products.data?.find((p) => p.id === id)?.name || "Product";

  return (
    <Page title="Sales" subtitle="Customers and orders" actions={canEdit && (
      <>
        <Button onClick={() => setForm({ kind: "customer" })}>New customer</Button>
        <Button primary onClick={() => { setLines([newLine()]); setForm({ kind: "order" }); }}>New order</Button>
      </>
    )}>
      <Notice notice={pendingNotice ? { ok: true, text: pendingNotice } : notice} />
      <Panel title="Receivables Aging">
        <Loaded state={arAging}>
          {(aging) => {
            const entries = Object.entries(aging.by_currency || {});
            return (
              <Table
                empty="No open receivables."
                head={["Currency", "Current", "1–30 days", "31–60 days", "61–90 days", "90+ days", "Total"]}
                rows={entries.map(([curr, b]) => ({
                  key: curr,
                  cells: [
                    curr,
                    money(Number(b.current || 0), curr),
                    money(Number(b["1_30"] || 0), curr),
                    money(Number(b["31_60"] || 0), curr),
                    money(Number(b["61_90"] || 0), curr),
                    money(Number(b["90_plus"] || 0), curr),
                    <strong key="t">{money(Number(b.total || 0), curr)}</strong>,
                  ],
                }))}
              />
            );
          }}
        </Loaded>
      </Panel>
      <Panel title="Credit Notes">
        <Loaded state={creditNotes}>
          {(list) => (
            <Table
              empty="No credit notes yet."
              head={["Number", "Date", "Total", "Linked Invoice", "Status", ...(canEdit ? ["Actions"] : [])]}
              rows={list.map((cn) => ({
                key: cn.id,
                cells: [
                  <span key="n" className="mono">{cn.credit_note_number}</span>,
                  formatDate(cn.issue_date),
                  money(Number(cn.total_amount), cn.currency),
                  cn.invoice_id ? cn.invoice_id.slice(0, 8) : "Standalone (2nd-person approval)",
                  <Status key="s" value={cn.status} />,
                  ...(canEdit ? [
                    <div key="a" style={{ display: "flex", gap: "6px" }}>
                      {cn.status === "draft" && (
                        <Button small disabled={busy} onClick={() => change(() => apiClient.post(`/api/v1/sales/credit-notes/${cn.id}/issue`), "The credit note was issued.")}>Issue</Button>
                      )}
                      {cn.status === "issued" && (
                        <Button small disabled={busy} onClick={() => setForm({ kind: "refund", creditNote: cn })}>Refund</Button>
                      )}
                    </div>,
                  ] : []),
                ],
              }))}
            />
          )}
        </Loaded>
      </Panel>
      <Panel title="Orders">
        <Loaded state={orders}>
          {(list) => (
            <>
              <Table
                empty="No orders yet."
                head={["Number", "Customer", "Date", "Lines", "Total", "Status", ...(canEdit ? ["Actions"] : [])]}
                rows={list.map((o) => ({
                  key: o.id,
                  cells: [
                    <span key="n" className="mono">{o.order_number}</span>, customers.data?.find((c) => c.id === o.customer_id)?.name || "—", formatDate(o.order_date),
                    <div key="l" className="text-xs">{o.lines.map((l) => <div key={l.id}>{quantity(l.quantity)} × {productName(l.product_id)}</div>)}</div>,
                    money(o.lines.reduce((sum, l) => sum + Number(l.line_total), 0), o.currency), <Status key="s" value={o.status} />,
                    ...(canEdit ? [
                      <div key="x" style={{ display: "flex", gap: "6px" }}>
                        {o.status === "draft" && <Button small disabled={busy} onClick={() => step(o, "confirm", "The order is confirmed.")}>Confirm</Button>}
                        {["confirmed", "partially_shipped"].includes(o.status) && <Button small disabled={busy} onClick={() => setForm({ kind: "ship", order: o })}>Ship</Button>}
                        {o.status === "shipped" && <Button small disabled={busy} onClick={() => step(o, "deliver", "The order is delivered.")}>Mark delivered</Button>}
                        {["partially_shipped", "shipped", "delivered"].includes(o.status) && <Button small disabled={busy} onClick={() => setForm({ kind: "return", order: o })}>Return</Button>}
                        {["draft", "confirmed"].includes(o.status) && (
                          <Button small danger disabled={busy} onClick={async () => { if (await confirm({ title: `Cancel order ${o.order_number}?`, description: "This sales order will be marked cancelled.", confirmLabel: "Cancel order", danger: true })) step(o, "cancel", "The order is cancelled."); }}>Cancel</Button>
                        )}
                      </div>,
                    ] : []),
                  ],
                }))}
              />
              <Latest count={list.length} />
            </>
          )}
        </Loaded>
      </Panel>
      <Panel title="Customers">
        <Loaded state={customers}>
          {(list) => (
            <Table
              empty="No customers yet."
              head={["Name", "Email", "Phone", "Currency", ...(canEdit ? ["Actions"] : [])]}
              rows={list.map((c) => ({
                key: c.id,
                cells: [
                  `${c.name}${c.is_active === 0 ? " (archived)" : ""}`,
                  c.email || "—",
                  c.phone || "—",
                  c.currency,
                  ...(canEdit ? [
                    <div key="a" style={{ display: "flex", gap: "6px" }}>
                      <Button small disabled={busy} onClick={() => setForm({ kind: "edit_customer", customer: c })}>Edit</Button>
                      {c.is_active !== 0 && <Button small danger disabled={busy} onClick={async () => {
                        if (await confirm({ title: `Archive customer ${c.name}?`, description: "Archived customers are hidden from new orders.", confirmLabel: "Archive", danger: true })) change(() => apiClient.post(`/api/v1/sales/customers/${c.id}/archive`), "The customer was archived.");
                      }}>Archive</Button>}
                    </div>,
                  ] : []),
                ],
              }))}
            />
          )}
        </Loaded>
      </Panel>
      {form && (
        <Modal
          wide={form.kind === "order"}
          title={
            form.kind === "customer"
              ? "New customer"
              : form.kind === "edit_customer"
                ? `Edit ${form.customer.name}`
                : form.kind === "order"
                  ? "New order"
                  : form.kind === "return"
                    ? `Return for ${form.order.order_number}`
                    : form.kind === "refund"
                      ? `Refund ${form.creditNote.credit_note_number}`
                      : `Ship ${form.order.order_number}`
          }
          onClose={() => setForm(null)}
        >
          <form onSubmit={save} style={formStyle}>
            {form.kind === "customer" && (
              <>
                <Labeled label="Name"><input name="name" required maxLength={255} style={inputStyle} /></Labeled>
                <Labeled label="Email (optional)"><input name="email" type="email" style={inputStyle} /></Labeled>
                <Labeled label="Phone (optional)"><input name="phone" maxLength={50} style={inputStyle} /></Labeled>
                <Labeled label="Billing address (optional)"><textarea name="billing_address" rows={2} style={inputStyle} /></Labeled>
                <Labeled label="Currency"><input name="currency" required pattern="[A-Z]{3}" defaultValue="USD" style={inputStyle} /></Labeled>
              </>
            )}
            {form.kind === "edit_customer" && (
              <>
                <Labeled label="Name"><input name="name" required maxLength={255} defaultValue={form.customer.name} style={inputStyle} /></Labeled>
                <Labeled label="Email (optional)"><input name="email" type="email" defaultValue={form.customer.email || ""} style={inputStyle} /></Labeled>
                <Labeled label="Phone (optional)"><input name="phone" maxLength={50} defaultValue={form.customer.phone || ""} style={inputStyle} /></Labeled>
                <Labeled label="Currency"><input name="currency" required pattern="[A-Z]{3}" defaultValue={form.customer.currency} style={inputStyle} /></Labeled>
              </>
            )}
            {form.kind === "order" && (
              <>
                <Labeled label="Number"><input name="order_number" required maxLength={100} style={inputStyle} /></Labeled>
                <Labeled label="Customer"><select name="customer_id" required style={inputStyle}><option value="">Choose...</option>{customers.data?.map((c) => <option key={c.id} value={c.id}>{c.name} ({c.currency})</option>)}</select></Labeled>
                <Labeled label="Date"><input name="order_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
                <OrderLines lines={lines} setLines={setLines} products={products.data || []} priceField="unit_price" />
              </>
            )}
            {form.kind === "ship" && (
              <>
                <Labeled label="From warehouse" hint="Enter quantities to ship now (supports partial shipments).">
                  <select name="warehouse_id" required style={inputStyle}>{warehouses.data?.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select>
                </Labeled>
                {form.order.lines.map((l) => {
                  const shipped = Number(l.quantity_shipped || 0);
                  const remaining = Math.max(0, Number(l.quantity) - shipped);
                  return (
                    <Labeled key={l.id} label={productName(l.product_id)} hint={`${quantity(shipped)} shipped of ${quantity(l.quantity)} (${quantity(remaining)} remaining).`}>
                      <input name={`line-${l.id}`} type="number" min="0" max={remaining} step="any" required defaultValue={remaining} style={inputStyle} />
                    </Labeled>
                  );
                })}
              </>
            )}
            {form.kind === "return" && (
              <>
                <Labeled label="To warehouse"><select name="warehouse_id" required style={inputStyle}>{warehouses.data?.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select></Labeled>
                <Labeled label="Return number"><input name="return_number" required maxLength={50} style={inputStyle} /></Labeled>
                <Labeled label="Return date"><input name="return_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
                <Labeled label="Reason (optional)"><input name="reason" style={inputStyle} /></Labeled>
                {form.order.lines.map((l) => {
                  const shipped = Number(l.quantity_shipped || 0);
                  return (
                    <Labeled key={l.id} label={productName(l.product_id)} hint={`${quantity(shipped)} shipped.`}>
                      <input name={`line-${l.id}`} type="number" min="0" max={shipped} step="any" required defaultValue="0" style={inputStyle} />
                    </Labeled>
                  );
                })}
              </>
            )}
            {form.kind === "refund" && (
              <>
                <Labeled label="Amount" hint={form.creditNote.invoice_id ? "Refunds over your org limit wait for a second person." : "Standalone refunds always wait for a second person."}>
                  <input name="amount" type="number" step="0.01" min="0.01" required defaultValue={form.creditNote.total_amount} style={inputStyle} />
                </Labeled>
                <Labeled label="Refund date"><input name="refund_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
                <Labeled label="Method"><input name="method" required defaultValue="wire" style={inputStyle} /></Labeled>
                <Labeled label="Reference (optional)"><input name="reference" style={inputStyle} /></Labeled>
                <Labeled label="Notes (optional)"><input name="notes" style={inputStyle} /></Labeled>
              </>
            )}
            <Notice notice={notice} />
            <Button primary type="submit" disabled={busy}>{form.kind === "ship" ? "Ship" : "Save"}</Button>
          </form>
        </Modal>
      )}
    </Page>
  );
}
