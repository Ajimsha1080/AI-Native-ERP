"use client";

import type { Dispatch, SetStateAction } from "react";
import { Button, inputStyle } from "./ui";

export interface Product {
  id: string;
  sku: string;
  name: string;
  unit_price: string;
  cost_price: string;
  currency: string;
  unit_of_measure: string;
  category: string | null;
  is_active?: number;
}

export interface Warehouse {
  id: string;
  name: string;
  code: string;
}

/** Amounts arrive as decimal strings. They are only turned into numbers for display. */
export function money(amount: string | number, currency: string) {
  try {
    return Number(amount).toLocaleString(undefined, { style: "currency", currency });
  } catch {
    return `${amount} ${currency}`; // not an ISO currency code
  }
}

export const quantity = (value: string | number) => Number(value).toLocaleString(undefined, { maximumFractionDigits: 4 });

export function today() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

/** Fields of a submitted form; empty ones are left out so that the API uses its defaults. */
export function formValues(form: HTMLFormElement): Record<string, string> {
  return Object.fromEntries([...new FormData(form)].filter(([, v]) => typeof v === "string" && v.trim() !== "")) as Record<string, string>;
}

/** The latest rows are shown; tell the user when there can be more. */
export function Latest({ count }: { count: number }) {
  return count >= 100 ? <p className="text-xs text-dim" style={{ marginTop: "12px" }}>The latest 100 are shown.</p> : null;
}

export interface OrderLine {
  key: number;
  product_id: string;
  quantity: string;
  price: string;
}

let lineCount = 0;
export const newLine = (): OrderLine => ({ key: ++lineCount, product_id: "", quantity: "1", price: "" });

export function OrderLines({ lines, setLines, products, priceField }: {
  lines: OrderLine[];
  setLines: Dispatch<SetStateAction<OrderLine[]>>;
  products: Product[];
  priceField: "unit_price" | "cost_price";
}) {
  const change = (key: number, values: Partial<OrderLine>) => setLines((all) => all.map((l) => (l.key === key ? { ...l, ...values } : l)));
  return (
    <fieldset style={{ border: "none", padding: 0 }}>
      <legend className="text-xs font-semibold text-dim" style={{ marginBottom: "6px" }}>Lines</legend>
      {lines.map((line) => (
        <div key={line.key} style={{ display: "grid", gridTemplateColumns: "3fr 1fr 1fr auto", gap: "8px", marginBottom: "8px" }}>
          <select aria-label="Product" required style={inputStyle} value={line.product_id}
            onChange={(e) => change(line.key, { product_id: e.target.value, price: products.find((p) => p.id === e.target.value)?.[priceField] || "" })}>
            <option value="">Product...</option>
            {products.map((p) => <option key={p.id} value={p.id}>{p.sku} · {p.name}</option>)}
          </select>
          <input aria-label="Quantity" required type="number" min="0.0001" step="any" style={inputStyle} value={line.quantity} onChange={(e) => change(line.key, { quantity: e.target.value })} />
          <input aria-label="Unit price" required type="number" min="0" step="any" placeholder="Price" style={inputStyle} value={line.price} onChange={(e) => change(line.key, { price: e.target.value })} />
          <Button aria-label="Remove line" disabled={lines.length === 1} onClick={() => setLines((all) => all.filter((l) => l.key !== line.key))}>✕</Button>
        </div>
      ))}
      <Button onClick={() => setLines((all) => [...all, newLine()])}>Add line</Button>
    </fieldset>
  );
}
