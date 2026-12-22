"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Button, Kpis, Labeled, Loaded, Modal, Notice, Page, Panel, Table, formStyle, inputStyle, useAction, useLoad } from "@/components/ui";
import { Latest, formValues, money, quantity, type Product, type Warehouse } from "@/components/erp";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useConfirm } from "@/components/ds/ConfirmDialog";

interface Level {
  id: string;
  product_id: string;
  warehouse_id: string;
  quantity_on_hand: string;
  reorder_point: string | null;
}

type Form =
  | { kind: "product" }
  | { kind: "edit_product"; product: Product }
  | { kind: "warehouse" }
  | { kind: "adjust"; product: Product }
  | { kind: "transfer"; product: Product };

function InventoryContent() {
  const { canPerform } = useAuth();
  const canEdit = canPerform(["owner", "admin", "manager"]);
  const searchParams = useSearchParams();
  const linkedSearch = searchParams.get("search") || "";
  const [search, setSearch] = useState(linkedSearch);
  const [page, setPage] = useState(1);
  // A search opened from the command palette replaces the current one
  useEffect(() => {
    if (!linkedSearch) return;
    setSearch(linkedSearch);
    setPage(1);
  }, [linkedSearch]);
  const productsUrl = `/api/v1/inventory/products?page=${page}&page_size=25${search.trim() ? `&search=${encodeURIComponent(search.trim())}` : ""}`;
  const products = useLoad<Product[]>(productsUrl);
  const warehouses = useLoad<Warehouse[]>("/api/v1/inventory/warehouses");
  const levels = useLoad<Level[]>("/api/v1/inventory/stock/levels");
  const { busy, notice, run } = useAction();
  const confirm = useConfirm();
  const [form, setForm] = useState<Form | null>(null);

  const save = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!form) return;
    const values = formValues(e.currentTarget);
    let ok = false;
    if (form.kind === "edit_product") {
      ok = await run(() => apiClient.patch(`/api/v1/inventory/products/${form.product.id}`, values), "The product was updated.");
    } else if (form.kind === "transfer") {
      ok = await run(() => apiClient.post("/api/v1/inventory/stock/transfer", { ...values, product_id: form.product.id }), "The stock was transferred.");
    } else {
      const [path, body, text] =
        form.kind === "adjust"
          ? ["stock/adjust", { ...values, product_id: form.product.id, movement_type: "adjustment" }, "The stock was adjusted."]
          : form.kind === "product"
            ? ["products", values, "The product was created."]
            : ["warehouses", values, "The warehouse was created."];
      ok = await run(() => apiClient.post(`/api/v1/inventory/${path}`, body), text);
    }
    if (ok) {
      setForm(null);
      products.reload();
      warehouses.reload();
      levels.reload();
    }
  };

  const archiveProduct = async (p: Product) => {
    const ok = await confirm({ title: `Archive ${p.sku}?`, description: "Archived products are hidden from new orders and invoices.", confirmLabel: "Archive", danger: true });
    if (!ok) return;
    if (await run(() => apiClient.post(`/api/v1/inventory/products/${p.id}/archive`), "The product was archived.")) {
      products.reload();
    }
  };

  const stockOf = (product: Product) => (levels.data || []).filter((l) => l.product_id === product.id);
  const isLow = (l: Level) => l.reorder_point !== null && Number(l.quantity_on_hand) <= Number(l.reorder_point);

  return (
    <Page title="Inventory" subtitle="Products and stock by warehouse" actions={canEdit && (
      <>
        <Button onClick={() => setForm({ kind: "warehouse" })}>New warehouse</Button>
        <Button primary onClick={() => setForm({ kind: "product" })}>New product</Button>
      </>
    )}>
      <Notice notice={notice} />
      <Loaded state={products}>
        {(list) => (
          <Loaded state={levels}>
            {(stock) => {
              return (
                <>
                  <Kpis items={[
                    { label: "Products", value: list.length >= 100 ? "100+" : list.length },
                    { label: "Warehouses", value: warehouses.data?.length ?? "—" },
                    { label: "At or below reorder point", value: stock.filter(isLow).length, delta: "Product and warehouse pairs", trend: stock.some(isLow) ? "down" : "flat" },
                  ]} />
                  <Panel title="Products" actions={<input aria-label="Search products" placeholder="Search..." value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }} style={{ ...inputStyle, width: "240px" }} />}>
                    <Table
                      empty={list.length ? "No product matches your search." : "No products yet."}
                      head={["SKU", "Name", "Sales price", "Cost", "On hand", "By warehouse", ...(canEdit ? ["Actions"] : [])]}
                      rows={list.map((p) => ({
                        key: p.id,
                        cells: [
                          <span key="k" className="mono">{p.sku}{p.is_active === 0 ? " (archived)" : ""}</span>,
                          p.name,
                          money(p.unit_price, p.currency || "USD"),
                          money(p.cost_price, p.currency || "USD"),
                          `${quantity(stockOf(p).reduce((sum, l) => sum + Number(l.quantity_on_hand), 0))} ${p.unit_of_measure}`,
                          <div key="w" className="text-xs">{stockOf(p).map((l) => (
                            <div key={l.id}>{warehouses.data?.find((w) => w.id === l.warehouse_id)?.name || "Warehouse"}: {quantity(l.quantity_on_hand)}{isLow(l) && <span style={{ color: "var(--danger)" }}> · reorder</span>}</div>
                          ))}</div>,
                          ...(canEdit ? [
                            <div key="a" style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                              <Button small disabled={busy || !warehouses.data?.length} title={warehouses.data?.length ? undefined : "Create a warehouse first"} onClick={() => setForm({ kind: "adjust", product: p })}>Adjust stock</Button>
                              {(warehouses.data?.length ?? 0) >= 2 && <Button small disabled={busy} onClick={() => setForm({ kind: "transfer", product: p })}>Transfer</Button>}
                              <Button small disabled={busy} onClick={() => setForm({ kind: "edit_product", product: p })}>Edit</Button>
                              {p.is_active !== 0 && <Button small danger disabled={busy} onClick={() => archiveProduct(p)}>Archive</Button>}
                            </div>,
                          ] : []),
                        ],
                      }))}
                    />
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: "8px" }}>
                      <Latest count={list.length} />
                      <div style={{ display: "flex", gap: "6px" }}>
                        <Button small disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>Previous</Button>
                        <span className="text-xs" style={{ alignSelf: "center" }}>Page {page}</span>
                        <Button small disabled={list.length < 25} onClick={() => setPage((p) => p + 1)}>Next</Button>
                      </div>
                    </div>
                  </Panel>
                </>
              );
            }}
          </Loaded>
        )}
      </Loaded>
      {form && (
        <Modal
          title={
            form.kind === "adjust"
              ? `Adjust stock of ${form.product.name}`
              : form.kind === "transfer"
                ? `Transfer stock of ${form.product.name}`
                : form.kind === "edit_product"
                  ? `Edit ${form.product.name}`
                  : form.kind === "product"
                    ? "New product"
                    : "New warehouse"
          }
          onClose={() => setForm(null)}
        >
          <form onSubmit={save} style={formStyle}>
            {form.kind === "product" && (
              <>
                <Labeled label="SKU"><input name="sku" required maxLength={100} style={inputStyle} /></Labeled>
                <Labeled label="Name"><input name="name" required maxLength={255} style={inputStyle} /></Labeled>
                <Labeled label="Currency"><input name="currency" required pattern="[A-Z]{3}" defaultValue="USD" style={inputStyle} /></Labeled>
                <Labeled label="Sales price"><input name="unit_price" type="number" min="0" step="any" required style={inputStyle} /></Labeled>
                <Labeled label="Cost"><input name="cost_price" type="number" min="0" step="any" required style={inputStyle} /></Labeled>
                <Labeled label="Unit"><input name="unit_of_measure" defaultValue="unit" maxLength={50} style={inputStyle} /></Labeled>
                <Labeled label="Category (optional)"><input name="category" maxLength={100} style={inputStyle} /></Labeled>
              </>
            )}
            {form.kind === "edit_product" && (
              <>
                <Labeled label="SKU"><input name="sku" required maxLength={100} defaultValue={form.product.sku} style={inputStyle} /></Labeled>
                <Labeled label="Name"><input name="name" required maxLength={255} defaultValue={form.product.name} style={inputStyle} /></Labeled>
                <Labeled label="Currency"><input name="currency" required pattern="[A-Z]{3}" defaultValue={form.product.currency || "USD"} style={inputStyle} /></Labeled>
                <Labeled label="Sales price"><input name="unit_price" type="number" min="0" step="any" required defaultValue={form.product.unit_price} style={inputStyle} /></Labeled>
                <Labeled label="Cost"><input name="cost_price" type="number" min="0" step="any" required defaultValue={form.product.cost_price} style={inputStyle} /></Labeled>
                <Labeled label="Unit"><input name="unit_of_measure" defaultValue={form.product.unit_of_measure} maxLength={50} style={inputStyle} /></Labeled>
                <Labeled label="Category (optional)"><input name="category" defaultValue={form.product.category || ""} maxLength={100} style={inputStyle} /></Labeled>
              </>
            )}
            {form.kind === "transfer" && (
              <>
                <Labeled label="From warehouse"><select name="from_warehouse_id" required style={inputStyle}>{warehouses.data?.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select></Labeled>
                <Labeled label="To warehouse"><select name="to_warehouse_id" required style={inputStyle}>{warehouses.data?.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select></Labeled>
                <Labeled label="Quantity"><input name="quantity" type="number" min="0.0001" step="any" required style={inputStyle} /></Labeled>
                <Labeled label="Notes (optional)"><input name="notes" style={inputStyle} /></Labeled>
              </>
            )}
            {form.kind === "warehouse" && (
              <>
                <Labeled label="Name"><input name="name" required maxLength={255} style={inputStyle} /></Labeled>
                <Labeled label="Code"><input name="code" required maxLength={50} style={inputStyle} /></Labeled>
                <Labeled label="Location (optional)"><input name="location" style={inputStyle} /></Labeled>
              </>
            )}
            {form.kind === "adjust" && (
              <>
                <Labeled label="Warehouse"><select name="warehouse_id" required style={inputStyle}>{warehouses.data?.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select></Labeled>
                <Labeled label="Change" hint="Positive adds stock, negative removes it. The value is booked in the ledger at cost."><input name="delta" type="number" step="any" required style={inputStyle} /></Labeled>
                <Labeled label="Reason"><input name="notes" required style={inputStyle} /></Labeled>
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

export default function InventoryPage() {
  return (
    <Suspense fallback={null}>
      <InventoryContent />
    </Suspense>
  );
}
