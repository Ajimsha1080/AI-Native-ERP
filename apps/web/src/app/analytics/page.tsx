"use client";

import Link from "next/link";
import { useEffect, useState, useCallback } from "react";
import { apiClient } from "@/lib/api-client";
import { Button, EmptyState, ErrorState, PageHeader, Skeleton, Stat } from "@/components/ds";

interface DashboardHomeSummary {
  pending_approvals?: number;
  overdue_invoices?: number;
  low_stock_count?: number;
  active_agents?: number;
}

export default function AnalyticsPage() {
  const [data, setData] = useState<DashboardHomeSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = (await apiClient.get("/api/v1/dashboard/home")) as DashboardHomeSummary | null;
      setData(res || {});
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load summary metrics.");
      setData(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <main className="main">
      <div className="content">
        <PageHeader
          breadcrumbs={["Workspace", "Analytics"]}
          title="Analytics"
          subtitle="Live operational counts from your workspace."
          actions={
            <Button variant="secondary" size="sm" onClick={load} disabled={loading}>
              Refresh
            </Button>
          }
        />

        {loading ? (
          <div className="kpi-grid">
            <Skeleton height={96} />
            <Skeleton height={96} />
            <Skeleton height={96} />
            <Skeleton height={96} />
          </div>
        ) : error ? (
          <ErrorState title="Could not load analytics" message={error} onRetry={load} />
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "24px" }}>
            <div className="kpi-grid">
              <Stat
                label="Pending Approvals"
                value={typeof data?.pending_approvals === "number" ? data.pending_approvals : "—"}
                meta="Awaiting human review"
              />
              <Stat
                label="Overdue Invoices"
                value={typeof data?.overdue_invoices === "number" ? data.overdue_invoices : "—"}
                meta="Past due date"
              />
              <Stat
                label="Low Stock SKUs"
                value={typeof data?.low_stock_count === "number" ? data.low_stock_count : "—"}
                meta="Below reorder point"
              />
              <Stat
                label="Active Agents"
                value={typeof data?.active_agents === "number" ? data.active_agents : "—"}
                meta="Configured in workspace"
              />
            </div>

            <EmptyState
              title="Time-series usage analytics are not available yet"
              description="No backend endpoint currently returns historical token savings or hours-saved metrics. View real financial statements in Finance or execution history in Agent Activity."
              action={
                <Link href="/activity" className="ds-btn ds-btn-primary ds-btn-sm">
                  View Agent Activity
                </Link>
              }
            />
          </div>
        )}
      </div>
    </main>
  );
}
