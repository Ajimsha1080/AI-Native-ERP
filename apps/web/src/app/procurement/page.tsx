"use client";

import { useState } from "react";
import { Button, Labeled, Loaded, Modal, Notice, Page, Panel, Status, Table, formStyle, formatDate, inputStyle, useAction, useLoad } from "@/components/ui";
import { Latest, OrderLines, formValues, money, newLine, quantity, today, type Product, type Warehouse } from "@/components/erp";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useConfirm } from "@/components/ds/ConfirmDialog";

interface Vendor {
  id: string;
  name: string;
  email: string | null;
  currency: string;
  is_active?: number;
}

interface PurchaseOrder {
  id: string;
  vendor_id: string;
  po_number: string;
  order_date: string;
  status: string;
  currency: string;
  lines: { id: string; product_id: string; quantity: string; quantity_received?: string; unit_cost: string; line_total: string }[];
}

interface VendorBill {
  id: string;
  vendor_id: string;
  bill_number: string;
  bill_date: string;
  due_date: string;
  status: string;
  total_amount: string;
  currency: string;
  payments?: { amount: string }[];
}

interface ApAging {
  as_of: string;
  by_currency: Record<string, Record<string, string>>;
}

type Form =
  | { kind: "vendor" }
  | { kind: "edit_vendor"; vendor: Vendor }
  | { kind: "order" }
  | { kind: "bill" }
  | { kind: "pay_bill"; bill: VendorBill }
  | { kind: "receive"; order: PurchaseOrder };

export default function ProcurementPage() {
  const { canPerform } = useAuth();
  const canEdit = canPerform(["owner", "admin", "manager"]);
  const orders = useLoad<PurchaseOrder[]>("/api/v1/purchasing/orders?page_size=100");
  const vendors = useLoad<Vendor[]>("/api/v1/purchasing/vendors?page_size=100");
  const bills = useLoad<VendorBill[]>("/api/v1/purchasing/bills?page_size=100");
  const aging = useLoad<ApAging>("/api/v1/purchasing/aging");
  const products = useLoad<Product[]>("/api/v1/inventory/products?page_size=100");
  const warehouses = useLoad<Warehouse[]>("/api/v1/inventory/warehouses");
  const { busy, notice, run } = useAction();
  const confirm = useConfirm();
  const [form, setForm] = useState<Form | null>(null);
  const [lines, setLines] = useState(() => [newLine()]);

  const change = async (action: () => Promise<unknown>, text: string) => {
    if (await run(action, text)) {
      setForm(null);
      orders.reload();
      vendors.reload();
      bills.reload();
      aging.reload();
    }
  };
  const save = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!form) return;
    const values = formValues(e.currentTarget);
    if (form.kind === "vendor") return change(() => apiClient.post("/api/v1/purchasing/vendors", values), "The vendor was created.");
    if (form.kind === "edit_vendor") return change(() => apiClient.patch(`/api/v1/purchasing/vendors/${form.vendor.id}`, values), "The vendor was updated.");
    if (form.kind === "bill") {
      const body = {
        ...values,
        currency: vendors.data?.find((v) => v.id === values.vendor_id)?.currency || "USD",
        lines: [{ description: values.description, quantity: values.quantity, unit_cost: values.unit_cost, tax_rate: values.tax_rate || "0" }],
      };
      return change(() => apiClient.post("/api/v1/purchasing/bills", body), "The vendor bill was created.");
    }
    if (form.kind === "pay_bill") {
      return change(() => apiClient.post("/api/v1/purchasing/bills/payments", { ...values, bill_id: form.bill.id }), "The vendor payment was recorded.");
    }
    if (form.kind === "order") {
      const body = {
        ...values,
        currency: vendors.data?.find((v) => v.id === values.vendor_id)?.currency,
        lines: lines.map((l) => ({ product_id: l.product_id, quantity: l.quantity, unit_cost: l.price })),
      };
      return change(() => apiClient.post("/api/v1/purchasing/orders", body), "The draft order was created. It must be approved before goods can be received.");
    }
    const received = form.order.lines
      .filter((l) => Number(values[`line-${l.id}`]) > 0)
      .map((l) => ({ po_line_id: l.id, quantity_received: values[`line-${l.id}`], warehouse_id: values.warehouse_id }));
    const body = { purchase_order_id: form.order.id, received_date: values.received_date, lines: received };
    return change(() => apiClient.post(`/api/v1/purchasing/orders/${form.order.id}/receipts`, body), "The goods are in stock.");
  };
  const vendorName = (id: string) => vendors.data?.find((v) => v.id === id)?.name || "—";
  const productName = (id: string) => products.data?.find((p) => p.id === id)?.name || "Product";

  return (
    <Page title="Procurement" subtitle="Vendors, purchase orders, and bills" actions={canEdit && (
      <>
        <Button onClick={() => setForm({ kind: "vendor" })}>New vendor</Button>
        <Button onClick={() => setForm({ kind: "bill" })}>New vendor bill</Button>
        <Button primary onClick={() => { setLines([newLine()]); setForm({ kind: "order" }); }}>New purchase order</Button>
      </>
    )}>
      <Notice notice={notice} />
      <Panel title="Purchase orders">
        <Loaded state={orders}>
          {(list) => (
            <>
              <Table
                empty="No purchase orders yet."
                head={["Number", "Vendor", "Date", "Lines", "Total", "Status", ...(canEdit ? ["Actions"] : [])]}
                rows={list.map((o) => ({
                  key: o.id,
                  cells: [
                    <span key="n" className="mono">{o.po_number}</span>, vendorName(o.vendor_id), formatDate(o.order_date),
                    <div key="l" className="text-xs">{o.lines.map((l) => <div key={l.id}>{quantity(l.quantity)} × {productName(l.product_id)}</div>)}</div>,
                    money(o.lines.reduce((sum, l) => sum + Number(l.line_total), 0), o.currency), <Status key="s" value={o.status} />,
                    ...(canEdit ? [
                      <div key="x" style={{ display: "flex", gap: "6px" }}>
                        {o.status === "draft" && <Button small disabled={busy} onClick={() => change(() => apiClient.post(`/api/v1/purchasing/orders/${o.id}/approve`), "The order is approved.")}>Approve</Button>}
                        {["sent", "acknowledged", "partially_received"].includes(o.status) && <Button small disabled={busy} onClick={() => setForm({ kind: "receive", order: o })}>Receive goods</Button>}
                        {["draft", "sent", "acknowledged"].includes(o.status) && (
                          <Button small danger disabled={busy} onClick={async () => {
                            if (await confirm({ title: `Cancel order ${o.po_number}?`, description: "This purchase order will be marked cancelled.", confirmLabel: "Cancel order", danger: true })) change(() => apiClient.post(`/api/v1/purchasing/orders/${o.id}/cancel`), "The order is cancelled.");
                          }}>Cancel</Button>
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
      <Panel title="Vendor bills">
        <Loaded state={bills}>
          {(list) => (
            <Table
              empty="No vendor bills yet."
              head={["Number", "Vendor", "Date", "Due", "Total", "Status", ...(canEdit ? ["Actions"] : [])]}
              rows={list.map((b) => ({
                key: b.id,
                cells: [
                  <span key="n" className="mono">{b.bill_number}</span>,
                  vendorName(b.vendor_id),
                  formatDate(b.bill_date),
                  formatDate(b.due_date),
                  money(b.total_amount, b.currency),
                  <Status key="s" value={b.status} />,
                  ...(canEdit ? [
                    <div key="x" style={{ display: "flex", gap: "6px" }}>
                      {b.status === "draft" && <Button small disabled={busy} onClick={() => change(() => apiClient.post(`/api/v1/purchasing/bills/${b.id}/approve`), "The vendor bill is approved.")}>Approve</Button>}
                      {b.status === "approved" && <Button small disabled={busy} onClick={() => setForm({ kind: "pay_bill", bill: b })}>Record payment</Button>}
                    </div>,
                  ] : []),
                ],
              }))}
            />
          )}
        </Loaded>
      </Panel>
      <Panel title="Accounts payable aging">
        <Loaded state={aging}>
          {(rep) => {
            const currencies = Object.entries(rep.by_currency || {});
            return currencies.length === 0 ? (
              <p className="text-xs">No unpaid approved vendor bills.</p>
            ) : (
              <Table
                empty="No unpaid approved vendor bills."
                head={["Currency", "Current", "1–30 days", "31–60 days", "61–90 days", "90+ days", "Total"]}
                rows={currencies.map(([c, vals]) => ({
                  key: c,
                  cells: [
                    c,
                    money(vals.current || 0, c),
                    money(vals["1_30"] || 0, c),
                    money(vals["31_60"] || 0, c),
                    money(vals["61_90"] || 0, c),
                    money(vals["90_plus"] || 0, c),
                    money(vals.total || 0, c),
                  ],
                }))}
              />
            );
          }}
        </Loaded>
      </Panel>
      <Panel title="Vendors">
        <Loaded state={vendors}>
          {(list) => (
            <Table
              empty="No vendors yet."
              head={["Name", "Email", "Currency", ...(canEdit ? ["Actions"] : [])]}
              rows={list.map((v) => ({
                key: v.id,
                cells: [
                  `${v.name}${v.is_active === 0 ? " (archived)" : ""}`,
                  v.email || "—",
                  v.currency,
                  ...(canEdit ? [
                    <div key="a" style={{ display: "flex", gap: "6px" }}>
                      <Button small disabled={busy} onClick={() => setForm({ kind: "edit_vendor", vendor: v })}>Edit</Button>
                      {v.is_active !== 0 && <Button small danger disabled={busy} onClick={async () => {
                        if (await confirm({ title: `Archive vendor ${v.name}?`, description: "Archived vendors are hidden from new purchase orders.", confirmLabel: "Archive", danger: true })) change(() => apiClient.post(`/api/v1/purchasing/vendors/${v.id}/archive`), "The vendor was archived.");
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
            form.kind === "vendor"
              ? "New vendor"
              : form.kind === "edit_vendor"
                ? `Edit ${form.vendor.name}`
                : form.kind === "bill"
                  ? "New vendor bill"
                  : form.kind === "pay_bill"
                    ? `Pay ${form.bill.bill_number}`
                    : form.kind === "order"
                      ? "New purchase order"
                      : `Receive ${form.order.po_number}`
          }
          onClose={() => setForm(null)}
        >
          <form onSubmit={save} style={formStyle}>
            {form.kind === "vendor" && (
              <>
                <Labeled label="Name"><input name="name" required maxLength={255} style={inputStyle} /></Labeled>
                <Labeled label="Email (optional)"><input name="email" type="email" style={inputStyle} /></Labeled>
                <Labeled label="Payment terms (optional)"><input name="payment_terms" maxLength={100} style={inputStyle} /></Labeled>
                <Labeled label="Currency"><input name="currency" required pattern="[A-Z]{3}" defaultValue="USD" style={inputStyle} /></Labeled>
              </>
            )}
            {form.kind === "edit_vendor" && (
              <>
                <Labeled label="Name"><input name="name" required maxLength={255} defaultValue={form.vendor.name} style={inputStyle} /></Labeled>
                <Labeled label="Email (optional)"><input name="email" type="email" defaultValue={form.vendor.email || ""} style={inputStyle} /></Labeled>
                <Labeled label="Currency"><input name="currency" required pattern="[A-Z]{3}" defaultValue={form.vendor.currency} style={inputStyle} /></Labeled>
              </>
            )}
            {form.kind === "bill" && (
              <>
                <Labeled label="Bill number"><input name="bill_number" required maxLength={50} style={inputStyle} /></Labeled>
                <Labeled label="Vendor"><select name="vendor_id" required style={inputStyle}><option value="">Choose...</option>{vendors.data?.map((v) => <option key={v.id} value={v.id}>{v.name} ({v.currency})</option>)}</select></Labeled>
                <Labeled label="Bill date"><input name="bill_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
                <Labeled label="Due date"><input name="due_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
                <Labeled label="Description"><input name="description" required style={inputStyle} /></Labeled>
                <Labeled label="Quantity"><input name="quantity" type="number" min="0.0001" step="any" defaultValue="1" required style={inputStyle} /></Labeled>
                <Labeled label="Unit cost"><input name="unit_cost" type="number" min="0" step="any" required style={inputStyle} /></Labeled>
                <Labeled label="Tax %"><input name="tax_rate" type="number" min="0" max="100" step="any" defaultValue="0" style={inputStyle} /></Labeled>
              </>
            )}
            {form.kind === "pay_bill" && (
              <>
                <Labeled label="Amount"><input name="amount" type="number" min="0.01" step="any" required defaultValue={Number(form.bill.total_amount)} style={inputStyle} /></Labeled>
                <Labeled label="Payment date"><input name="payment_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
                <Labeled label="Method"><select name="method" required style={inputStyle}><option value="bank_transfer">Bank transfer</option><option value="card">Card</option><option value="cash">Cash</option></select></Labeled>
                <Labeled label="Reference (optional)"><input name="reference" style={inputStyle} /></Labeled>
              </>
            )}
            {form.kind === "order" && (
              <>
                <Labeled label="Number"><input name="po_number" required maxLength={100} style={inputStyle} /></Labeled>
                <Labeled label="Vendor"><select name="vendor_id" required style={inputStyle}><option value="">Choose...</option>{vendors.data?.map((v) => <option key={v.id} value={v.id}>{v.name} ({v.currency})</option>)}</select></Labeled>
                <Labeled label="Date"><input name="order_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
                <OrderLines lines={lines} setLines={setLines} products={products.data || []} priceField="cost_price" />
              </>
            )}
            {form.kind === "receive" && (
              <>
                <Labeled label="Warehouse"><select name="warehouse_id" required style={inputStyle}>{warehouses.data?.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select></Labeled>
                <Labeled label="Received on"><input name="received_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
                {form.order.lines.map((l) => {
                  const rec = Number(l.quantity_received || 0);
                  const remaining = Math.max(0, Number(l.quantity) - rec);
                  return (
                    <Labeled key={l.id} label={productName(l.product_id)} hint={`${quantity(rec)} received of ${quantity(l.quantity)} (${quantity(remaining)} remaining).`}>
                      <input name={`line-${l.id}`} type="number" min="0" max={remaining} step="any" required defaultValue={remaining} style={inputStyle} />
                    </Labeled>
                  );
                })}
              </>
            )}
            <Notice notice={notice} />
            <Button primary type="submit" disabled={busy}>Save</Button>
          </form>
        </Modal>
      )}
    </Page>
  );
}
