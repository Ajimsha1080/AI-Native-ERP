"use client";

import { useState } from "react";
import {
  Badge,
  Button,
  Card,
  DatePicker,
  Dialog,
  Drawer,
  EmptyState,
  ErrorState,
  Input,
  Money,
  PageHeader,
  Select,
  Skeleton,
  Stat,
  Table,
  Tabs,
  Toast,
  Tooltip,
} from "@/components/ds";

export default function ComponentsShowcase() {
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [tab, setTab] = useState("all");
  const [dialogOpen, setDialogOpen] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [showToast, setShowToast] = useState(true);

  const toggleTheme = () => {
    const next = theme === "light" ? "dark" : "light";
    setTheme(next);
    document.documentElement.setAttribute("data-theme", next);
  };

  return (
    <div style={{ maxWidth: "1200px", margin: "0 auto", padding: "32px 24px", display: "flex", flexDirection: "column", gap: "24px" }}>
      <PageHeader
        breadcrumbs={["Dev", "Design System"]}
        title="Component Showcase"
        subtitle="Neutral greys, single cobalt accent (#2563EB), 4px spacing grid, tabular figures. Unavailable in production."
        actions={
          <Button variant="secondary" onClick={toggleTheme}>
            Switch to {theme === "light" ? "Dark" : "Light"} theme
          </Button>
        }
      />

      {showToast && (
        <Toast
          tone="success"
          message="Example server-confirmed notification banner."
          onDismiss={() => setShowToast(false)}
        />
      )}

      <div className="kpi-grid">
        <Stat label="Pending Approvals (sample)" value="3" meta="Awaiting human review" tone="warning" />
        <Stat label="Overdue Invoices (sample)" value={<Money amount={4250.5} currency="USD" />} meta="2 invoices past due" tone="danger" />
        <Stat label="Low Stock SKUs (sample)" value="0" meta="All warehouses stocked" tone="success" />
        <Stat label="EUR Open Balance (sample)" value={<Money amount={1890} currency="EUR" locale="de-DE" />} meta="Separate currency total" />
      </div>

      <Card title="Buttons & Badges" description="Primary, secondary, ghost, danger, loading, disabled, and semantic status badges with symbols.">
        <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
          <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" }}>
            <Button variant="primary">Primary</Button>
            <Button variant="secondary">Secondary</Button>
            <Button variant="ghost">Ghost</Button>
            <Button variant="danger">Danger</Button>
            <Button variant="primary" loading>Saving</Button>
            <Button variant="secondary" disabled>Disabled</Button>
            <Tooltip content="Keyboard shortcut: Ctrl+K">
              <Button variant="secondary" size="sm">Hover or focus for tooltip</Button>
            </Tooltip>
          </div>
          <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
            <Badge tone="neutral">Draft</Badge>
            <Badge tone="accent">In Review</Badge>
            <Badge tone="success">Approved</Badge>
            <Badge tone="warning">Pending</Badge>
            <Badge tone="danger">Rejected</Badge>
          </div>
        </div>
      </Card>

      <Card title="Form Controls" description="Input, Select, and DatePicker with label, hint, error, and disabled states.">
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: "16px" }}>
          <Input label="Vendor name" placeholder="Acme Supplies" hint="Shown on purchase orders and approvals." />
          <Input label="Amount" defaultValue="-10.00" error="Amount must be greater than zero." />
          <Select
            label="Currency"
            defaultValue="USD"
            options={[
              { value: "USD", label: "USD — US Dollar" },
              { value: "EUR", label: "EUR — Euro" },
              { value: "INR", label: "INR — Indian Rupee" },
            ]}
          />
          <DatePicker label="Due date" defaultValue="2026-12-31" />
          <Input label="Disabled field" defaultValue="Read-only value" disabled />
        </div>
      </Card>

      <Card
        title="Tabs & Dense Table"
        description="Right-aligned tabular numbers with locale-aware Money formatting and sample multilingual text."
        actions={
          <div className="flex gap-2">
            <Button size="sm" onClick={() => setDialogOpen(true)}>Open Dialog</Button>
            <Button size="sm" onClick={() => setDrawerOpen(true)}>Open Drawer</Button>
          </div>
        }
      >
        <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
          <Tabs
            activeId={tab}
            onChange={setTab}
            tabs={[
              { id: "all", label: "All", count: 3 },
              { id: "usd", label: "USD", count: 2 },
              { id: "inr", label: "INR", count: 1 },
            ]}
          />
          <Table
            caption="Sample records (design showcase only, not live ERP data)"
            columns={[
              { key: "ref", label: "Reference" },
              { key: "party", label: "Party" },
              { key: "status", label: "Status" },
              { key: "amount", label: "Amount", align: "right" },
            ]}
            rows={[
              {
                key: "1",
                cells: [<span key="r" className="mono">INV-1001</span>, "Acme Corp (EN)", <Badge key="s" tone="success">Paid</Badge>, <Money key="a" amount={12400.5} currency="USD" />],
              },
              {
                key: "2",
                cells: [<span key="r" className="mono">INV-1002</span>, "भारती सप्लायर्स (HI) · தமிழ் (TA)", <Badge key="s" tone="warning">Pending</Badge>, <Money key="a" amount={85200} currency="INR" locale="en-IN" />],
              },
              {
                key: "3",
                cells: [<span key="r" className="mono">INV-1003</span>, <span key="p" dir="rtl">شركة النور للتجارة (AR)</span>, <Badge key="s" tone="danger">Overdue</Badge>, <Money key="a" amount={980} currency="USD" />],
              },
            ].filter((r) => (tab === "all" ? true : tab === "inr" ? r.key === "2" : r.key !== "2"))}
          />
        </div>
      </Card>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: "16px" }}>
        <Card title="Loading Skeleton">
          <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
            <Skeleton height={20} width="60%" />
            <Skeleton height={14} width="100%" />
            <Skeleton height={14} width="85%" />
          </div>
        </Card>
        <EmptyState
          title="No invoices yet"
          description="Create your first invoice to start tracking receivables and ledger postings."
          action={<Button variant="primary" size="sm">Create invoice</Button>}
        />
        <ErrorState
          message="The server returned HTTP 503 while loading approvals."
          onRetry={() => setShowToast(true)}
        />
      </div>

      <Dialog
        open={dialogOpen}
        title="Confirm approval"
        description="This action will be recorded in the audit log."
        onClose={() => setDialogOpen(false)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setDialogOpen(false)}>Cancel</Button>
            <Button variant="primary" onClick={() => setDialogOpen(false)}>Confirm</Button>
          </>
        }
      >
        <p className="text-sm text-dim">
          Approve purchase order <span className="mono">PO-2026-042</span> for <Money amount={1450} currency="USD" />?
        </p>
      </Dialog>

      <Drawer
        open={drawerOpen}
        title="Record details"
        subtitle="INV-1001 · Acme Corp"
        onClose={() => setDrawerOpen(false)}
        footer={<Button variant="secondary" onClick={() => setDrawerOpen(false)}>Close</Button>}
      >
        <div style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
          <Stat label="Total" value={<Money amount={12400.5} currency="USD" />} />
          <Badge tone="success">Paid</Badge>
          <p className="text-sm text-dim">Drawer panels keep dense table context visible while inspecting a single record.</p>
        </div>
      </Drawer>
    </div>
  );
}
