"use client";

import { useState, useEffect, useMemo, useCallback } from "react";
import { apiClient } from "../../lib/api-client";
import { useAuth } from "../../lib/auth-context";
import { Pagination } from "../../components/Pagination";
import { EmptyState } from "../../components/EmptyState";
import { ErrorState } from "../../components/ErrorState";
import { RoleBadge } from "../../components/RoleBadge";

interface AuditLogItem {
  id?: string;
  time: string;
  actor: string;
  action: string;
  system: string;
  risk: string;
  status: string;
  is_ai?: boolean;
}

interface AuditDashboardData {
  logs?: AuditLogItem[];
}

export default function AuditPage() {
  const { user, canPerform } = useAuth();
  const [data, setData] = useState<AuditDashboardData | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [riskFilter, setRiskFilter] = useState("all");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  const canExportLogs = canPerform(["owner", "admin", "manager"]);

  const [exportNotice, setExportNotice] = useState<string | null>(null);

  const handleExportCSV = () => {
    const logs = data?.logs || [];
    if (logs.length === 0) {
      setExportNotice("No audit logs to export.");
      return;
    }
    setExportNotice(null);
    const csvCell = (val: unknown) => {
      const raw = val == null ? "" : String(val);
      const safe = /^[=+\-@\t\r]/.test(raw) ? `'${raw}` : raw;
      return `"${safe.replace(/"/g, '""')}"`;
    };
    const headers = ["Time", "Actor", "Action", "System", "Status", "Risk"];
    const rows = logs.map((l) => [
      csvCell(l.time),
      csvCell(l.actor),
      csvCell(l.action),
      csvCell(l.system),
      csvCell(l.status),
      csvCell(l.risk),
    ]);
    const csvContent = [headers.map(csvCell).join(","), ...rows.map((r) => r.join(","))].join("\n");
    const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.setAttribute("href", url);
    link.setAttribute("download", `audit_logs_${new Date().toISOString().slice(0, 10)}.csv`);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  const fetchLogs = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const res = await apiClient.get("/api/v1/dashboard/audit");
      setData(res);
    } catch (err: any) {
      setError(err.message || "Failed to load audit logs");
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchLogs();
  }, [fetchLogs]);

  // Filter logs
  const filteredLogs = useMemo(() => {
    const list = data?.logs || [];
    return list.filter((log) => {
      const matchSearch =
        log.actor.toLowerCase().includes(search.toLowerCase()) ||
        log.action.toLowerCase().includes(search.toLowerCase()) ||
        log.system.toLowerCase().includes(search.toLowerCase());
      const matchRisk =
        riskFilter === "all" || log.risk.toLowerCase() === riskFilter.toLowerCase();
      return matchSearch && matchRisk;
    });
  }, [data, search, riskFilter]);

  // Paginated logs
  const paginatedLogs = useMemo(() => {
    const start = (page - 1) * pageSize;
    return filteredLogs.slice(start, start + pageSize);
  }, [filteredLogs, page, pageSize]);

  return (
    <main className="main">
      <div className="content page-content">
        <header className="page-head">
          <div>
            <div className="page-head-title">
              <h1>Audit logs</h1>
              <RoleBadge />
            </div>
            <p className="page-head-sub">Every human and AI action across your workspace, in order.</p>
          </div>
          {canExportLogs && (
            <div className="page-head-actions">
              <button type="button" className="ds-btn ds-btn-secondary ds-btn-md" onClick={handleExportCSV}>
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                  <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                  <polyline points="7 10 12 15 17 10" />
                  <line x1="12" y1="15" x2="12" y2="3" />
                </svg>
                Export CSV
              </button>
            </div>
          )}
        </header>
        <div className="search-field" style={{ width: "100%", maxWidth: 420 }}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <path d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
          </svg>
          <input
            type="text"
            className="ds-input"
            aria-label="Search audit events"
            placeholder="Search events or trace IDs…"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
          />
        </div>

        {exportNotice && (
          <div role="status" className="ds-toast ds-toast-warning" style={{ marginBottom: "16px" }}>
            <span>{exportNotice}</span>
          </div>
        )}

        {/* Loading State */}
        {isLoading && (
          <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
            <div className="skeleton" style={{ height: "48px", borderRadius: "8px" }} />
            <div className="skeleton" style={{ height: "350px", borderRadius: "8px" }} />
          </div>
        )}

        {/* Error State */}
        {!isLoading && error && (
          <ErrorState
            title="Failed to load system audit trail"
            message={error}
            onRetry={fetchLogs}
          />
        )}

        {/* Loaded Logs */}
        {!isLoading && !error && data && (
          <>
            {/* Filter Toolbar */}
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "16px" }}>
              <div className="segmented" role="group" aria-label="Risk level">
                {["all", "High", "Medium", "Low"].map((rf) => (
                  <button
                    key={rf}
                    type="button"
                    aria-pressed={riskFilter === rf}
                    onClick={() => {
                      setRiskFilter(rf);
                      setPage(1);
                    }}
                  >
                    {rf === "all" ? "All" : rf}
                  </button>
                ))}
              </div>
              <span className="text-xs text-dim">{filteredLogs.length} events logged</span>
            </div>

            {/* Empty State vs Table */}
            {filteredLogs.length === 0 ? (
              <EmptyState
                title="No audit events found"
                description={
                  search || riskFilter !== "all"
                    ? "No audit events match your search or filter."
                    : "The system audit trail is currently empty."
                }
                actionLabel={search || riskFilter !== "all" ? "Reset Filters" : undefined}
                onAction={() => {
                  setSearch("");
                  setRiskFilter("all");
                }}
              />
            ) : (
              <div className="table-wrapper">
                <table>
                  <thead>
                    <tr>
                      <th>Timestamp</th>
                      <th>Actor</th>
                      <th>Action</th>
                      <th>Target System</th>
                      <th>Risk Level</th>
                      <th>Execution Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {paginatedLogs.map((log, i) => (
                      <tr key={i}>
                        <td className="mono text-faint">{log.time}</td>
                        <td>
                          {log.is_ai ? (
                            <span className="badge ai">{log.actor}</span>
                          ) : (
                            <span className="font-medium">{log.actor}</span>
                          )}
                        </td>
                        <td className="font-medium">{log.action}</td>
                        <td className="text-dim">{log.system}</td>
                        <td>
                          <span
                            className={`badge ${
                              log.risk.toLowerCase() === "high"
                                ? "error"
                                : log.risk.toLowerCase() === "medium"
                                ? "warning"
                                : "active"
                            }`}
                          >
                            {log.risk}
                          </span>
                        </td>
                        <td>
                          <span
                            className={`badge ${
                              log.status.toLowerCase() === "verified" || log.status.toLowerCase() === "success"
                                ? "active"
                                : "error"
                            }`}
                          >
                            {log.status}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>

                {/* Pagination Controls */}
                <Pagination
                  currentPage={page}
                  totalItems={filteredLogs.length}
                  pageSize={pageSize}
                  onPageChange={setPage}
                  onPageSizeChange={(newSize) => {
                    setPageSize(newSize);
                    setPage(1);
                  }}
                />
              </div>
            )}
          </>
        )}
      </div>
    </main>
  );
}
