"use client";

import Link from "next/link";
import { Kpis, Loaded, Page, Panel, Status, Table, formatDate, useLoad } from "@/components/ui";
import { quantity } from "@/components/erp";

interface Order {
  id: string;
  order_number: string;
  order_date: string;
  status: string;
  lines: { id: string; quantity: string }[];
}

interface Operations {
  stockMovements: number;
  activeWarehouses: number;
}

const units = (order: Order) => quantity(order.lines.reduce((sum, l) => sum + Number(l.quantity), 0));

export default function OperationsPage() {
  const confirmed = useLoad<Order[]>("/api/v1/sales/orders?status=confirmed&page_size=100");
  const shipped = useLoad<Order[]>("/api/v1/sales/orders?status=shipped&page_size=100");
  const totals = useLoad<Operations>("/api/v1/dashboard/operations");
  const count = (orders: Order[] | null) => (orders === null ? "—" : orders.length >= 100 ? "100+" : orders.length);

  return (
    <Page title="Operations" subtitle="Fulfillment" actions={<Link href="/sales" className="btn btn-primary text-xs">Open orders</Link>}>
      <Kpis items={[
        { label: "Waiting to be shipped", value: count(confirmed.data) },
        { label: "On the way", value: count(shipped.data) },
        { label: "Stock movements", value: totals.data?.stockMovements ?? "—", delta: "All time" },
        { label: "Active warehouses", value: totals.data?.activeWarehouses ?? "—" },
      ]} />
      {([["Waiting to be shipped", confirmed], ["On the way", shipped]] as const).map(([title, state]) => (
        <Panel key={title} title={title}>
          <Loaded state={state}>
            {(orders) => (
              <Table empty="No orders." head={["Order", "Date", "Units", "Status"]}
                rows={orders.map((o) => ({ key: o.id, cells: [<span key="n" className="mono">{o.order_number}</span>, formatDate(o.order_date), units(o), <Status key="s" value={o.status} />] }))} />
            )}
          </Loaded>
        </Panel>
      ))}
      <p className="text-xs text-dim">Carriers are not connected, so delivery times and tracking are not available.</p>
    </Page>
  );
}
