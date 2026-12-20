"use client";

import { useState, useEffect, useMemo, useCallback } from "react";
import { apiClient } from "../../lib/api-client";
import { useAuth } from "../../lib/auth-context";
import { Pagination } from "../../components/Pagination";
import { EmptyState } from "../../components/EmptyState";
import { ErrorState } from "../../components/ErrorState";
import { RoleBadge } from "../../components/RoleBadge";

interface LineItem {
  product_id?: string;
  product_name?: string;
  sku?: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  currency?: string;
}

interface ApprovalItem {
  id: string;
  title: string;
  subtitle: string;
  amount: string;
  currency?: string;
  vendor_name?: string | null;
  product_name?: string | null;
  warehouse_name?: string | null;
  invoice_number?: string | null;
  credit_note_number?: string | null;
  reason?: string | null;
  line_items?: LineItem[];
  agent: string;
  system: string;
  time: string;
  status: "pending" | "approved" | "rejected";
  urgent?: boolean;
  details?: string[];
}

export default function ApprovalsPage() {
  const { user, canPerform } = useAuth();
  const [activeTab, setActiveTab] = useState<"pending" | "approved" | "rejected">("pending");
  const [items, setItems] = useState<ApprovalItem[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const [selectedItem, setSelectedItem] = useState<ApprovalItem | null>(null);
  const [editAmount, setEditAmount] = useState("");
  const [editDelta, setEditDelta] = useState("");
  const [editJournalLines, setEditJournalLines] = useState<Array<{ account_id: string; debit: string; credit: string }>>([]);
  const [editLines, setEditLines] = useState<LineItem[]>([]);
  const [editNotes, setEditNotes] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(5);

  const canAuthorize = canPerform(["owner", "admin", "manager"]);

  const fetchApprovals = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const data = await apiClient.get("/api/v1/actions/approvals-queue");
      setItems(Array.isArray(data) ? data : []);
    } catch (err: any) {
      setError(err.message || "Failed to fetch approvals queue");
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchApprovals();
  }, [fetchApprovals]);

  const handleApprove = async (id: string) => {
    if (!canAuthorize || busyId) return;
    setBusyId(id);
    setActionNotice(null);
    try {
      await apiClient.post(`/api/v1/actions/${id}/approve`, {
        action_on_action: "approve",
        comments: "Approved via Approvals Gate",
      });
      setSelectedItem((cur) => (cur?.id === id ? null : cur));
      setActionNotice({ ok: true, text: "Approval recorded." });
      await fetchApprovals();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Approval failed. No changes were saved.";
      setActionNotice({ ok: false, text: msg });
      await fetchApprovals();
    } finally {
      setBusyId(null);
    }
  };

  const handleReject = async (id: string) => {
    if (!canAuthorize || busyId) return;
    setBusyId(id);
    setActionNotice(null);
    try {
      await apiClient.post(`/api/v1/actions/${id}/reject`, {
        rejection_reason: "Declined by Executive via Approvals Gate",
      });
      setSelectedItem((cur) => (cur?.id === id ? null : cur));
      setActionNotice({ ok: true, text: "Action rejected." });
      await fetchApprovals();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Rejection failed. No changes were saved.";
      setActionNotice({ ok: false, text: msg });
      await fetchApprovals();
    } finally {
      setBusyId(null);
    }
  };

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedItem || !canAuthorize || busyId) return;
    const isStock = selectedItem.title === "adjust_stock";
    const isJournal = selectedItem.title === "post_journal_entry";
    const hasLines = editLines.length > 0;
    const payload: Record<string, unknown> = {
      description: editNotes ? `${selectedItem.subtitle} (Note: ${editNotes})` : selectedItem.subtitle,
    };
    if (isStock) {
      const deltaNum = Number(editDelta);
      if (!Number.isFinite(deltaNum) || deltaNum === 0) {
        setActionNotice({ ok: false, text: "Quantity change must be a non-zero number." });
        return;
      }
      payload.action_data = { delta: deltaNum };
    } else if (isJournal) {
      const parsed = editJournalLines.map((l) => ({
        account_id: l.account_id,
        debit: Number(l.debit || 0),
        credit: Number(l.credit || 0),
      }));
      const totalDr = parsed.reduce((s, l) => s + l.debit, 0);
      const totalCr = parsed.reduce((s, l) => s + l.credit, 0);
      if (parsed.length < 2 || Math.abs(totalDr - totalCr) > 0.005 || totalDr <= 0) {
        setActionNotice({ ok: false, text: "Journal entry total debit must equal total credit and be greater than zero." });
        return;
      }
      payload.action_data = { lines: parsed };
    } else if (hasLines) {
      payload.action_data = {
        lines: editLines.map((l) => ({
          product_id: l.product_id,
          quantity: Number(l.quantity),
          unit_cost: Number(l.unit_price),
        })),
      };
    } else {
      payload.amount = editAmount || selectedItem.amount;
    }
    setBusyId(selectedItem.id);
    setActionNotice(null);
    try {
      await apiClient.put(`/api/v1/actions/${selectedItem.id}`, payload);
      setSelectedItem(null);
      setEditNotes("");
      setEditLines([]);
      setEditDelta("");
      setEditJournalLines([]);
      setActionNotice({ ok: true, text: "Action parameters updated." });
      await fetchApprovals();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to save adjustments. The action was not changed.";
      setActionNotice({ ok: false, text: msg });
    } finally {
      setBusyId(null);
    }
  };

  const filteredItems = useMemo(() => {
    return items.filter((item) => item.status === activeTab);
  }, [items, activeTab]);

  const paginatedItems = useMemo(() => {
    const start = (page - 1) * pageSize;
    return filteredItems.slice(start, start + pageSize);
  }, [filteredItems, page, pageSize]);

  const pendingCount = items.filter((i) => i.status === "pending").length;
  const approvedCount = items.filter((i) => i.status === "approved").length;
  const rejectedCount = items.filter((i) => i.status === "rejected").length;

  return (
    <main className="main">
      <div className="topbar">
        <div className="flex items-center gap-3">
          <span className="breadcrumb">Approvals</span>
          <RoleBadge />
        </div>
      </div>

      <div className="content">
        {actionNotice && (
          <div
            role={actionNotice.ok ? "status" : "alert"}
            style={{
              marginBottom: "16px",
              padding: "12px 14px",
              borderRadius: "8px",
              fontSize: "13px",
              border: `1px solid ${actionNotice.ok ? "var(--verified)" : "var(--danger)"}`,
              color: actionNotice.ok ? "var(--verified)" : "var(--danger)",
              background: "var(--surface)",
            }}
          >
            {actionNotice.text}
          </div>
        )}
        {/* KPI Metrics */}
        <div className="kpi-grid" style={{ marginBottom: "24px" }}>
          <div className="kpi-card">
            <div className="kpi-label">Pending Approval Queue</div>
            <div className="kpi-val">{pendingCount} Items</div>
            <div className={`kpi-delta ${pendingCount > 0 ? "down" : "up"}`}>
              {pendingCount > 0 ? "Requires Action" : "Queue Clear"}
            </div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">AI Safety Threshold</div>
            <div className="kpi-val">$1,000.00</div>
            <div className="kpi-delta up">Human-in-the-Loop Active</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Authorization Gate</div>
            <div className="kpi-val">{canAuthorize ? "Authorized" : "Read-Only"}</div>
            <div className="kpi-delta up">Multi-Tenant Isolation</div>
          </div>
        </div>

        {/* Tab Filters */}
        <div
          style={{
            display: "flex",
            gap: "8px",
            marginBottom: "24px",
            borderBottom: "1px solid var(--border-soft)",
            paddingBottom: "12px",
          }}
        >
          <button
            className={`btn ${activeTab === "pending" ? "btn-primary" : "btn-secondary"}`}
            onClick={() => {
              setActiveTab("pending");
              setPage(1);
            }}
          >
            Pending ({pendingCount})
          </button>
          <button
            className={`btn ${activeTab === "approved" ? "btn-primary" : "btn-secondary"}`}
            onClick={() => {
              setActiveTab("approved");
              setPage(1);
            }}
          >
            Approved ({approvedCount})
          </button>
          <button
            className={`btn ${activeTab === "rejected" ? "btn-primary" : "btn-secondary"}`}
            onClick={() => {
              setActiveTab("rejected");
              setPage(1);
            }}
          >
            Rejected ({rejectedCount})
          </button>
        </div>

        {/* Loading State */}
        {isLoading && (
          <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
            <div className="skeleton" style={{ height: "140px", borderRadius: "12px" }} />
            <div className="skeleton" style={{ height: "140px", borderRadius: "12px" }} />
          </div>
        )}

        {/* Error State */}
        {!isLoading && error && (
          <ErrorState
            title="Failed to load approvals queue"
            message={error}
            onRetry={fetchApprovals}
          />
        )}

        {/* Loaded List / Empty State */}
        {!isLoading && !error && (
          <>
            {filteredItems.length === 0 ? (
              <EmptyState
                title={`No ${activeTab.toUpperCase()} approvals in queue`}
                description={
                  activeTab === "pending"
                    ? "Your approval queue is clear. When an automated agent action exceeds the safety threshold ($1,000), it will appear here for authorization."
                    : `No items are currently marked as ${activeTab}.`
                }
                actionLabel={activeTab !== "pending" ? "View Pending Queue" : undefined}
                onAction={() => setActiveTab("pending")}
              />
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
                {paginatedItems.map((item) => (
                  <div
                    key={item.id}
                    className="kpi-card"
                    style={{
                      borderLeft: `4px solid ${item.urgent ? "var(--danger)" : "var(--ai-core)"}`,
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: "8px" }}>
                      <div>
                        <h3 style={{ fontSize: "16px", fontWeight: 600, color: "var(--text)" }}>{item.title}</h3>
                        <p style={{ fontSize: "13px", color: "var(--text-dim)", marginTop: "2px" }}>{item.subtitle}</p>
                      </div>
                      <div className="mono" style={{ fontSize: "18px", fontWeight: 700, color: "var(--text)" }}>
                        {item.amount}
                      </div>
                    </div>

                    <div style={{ display: "flex", gap: "8px", alignItems: "center", marginBottom: "12px", fontSize: "12px" }}>
                      <span className="badge ai">{item.agent}</span>
                      <span className="badge" style={{ background: "var(--surface-2)", color: "var(--text-dim)" }}>
                        {item.system}
                      </span>
                      {item.currency && (
                        <span className="badge" style={{ background: "var(--surface-2)", color: "var(--text)" }}>
                          {item.currency}
                        </span>
                      )}
                      <span style={{ marginLeft: "auto", color: "var(--text-faint)", fontSize: "11px" }}>{item.time}</span>
                    </div>

                    {(item.vendor_name || item.warehouse_name || item.invoice_number || item.credit_note_number || item.product_name || item.reason || (item.line_items && item.line_items.length > 0)) && (
                      <div style={{ fontSize: "12px", color: "var(--text-dim)", background: "var(--surface-2)", padding: "10px 12px", borderRadius: "8px", marginBottom: "12px", display: "flex", flexDirection: "column", gap: "4px" }}>
                        {item.vendor_name && <div><strong>Vendor:</strong> {item.vendor_name}</div>}
                        {item.warehouse_name && <div><strong>Warehouse:</strong> {item.warehouse_name}</div>}
                        {item.invoice_number && <div><strong>Invoice:</strong> {item.invoice_number}</div>}
                        {item.credit_note_number && <div><strong>Credit note:</strong> {item.credit_note_number}</div>}
                        {item.product_name && <div><strong>Product:</strong> {item.product_name}</div>}
                        {item.reason && <div><strong>Reason:</strong> {item.reason}</div>}
                        {item.line_items && item.line_items.length > 0 && (
                          <div style={{ marginTop: "4px" }}>
                            <strong>Line items:</strong>
                            <ul style={{ margin: "4px 0 0 16px", padding: 0 }}>
                              {item.line_items.map((li, idx) => (
                                <li key={idx}>
                                  {li.product_name || li.product_id || "Item"} × {li.quantity} @ {li.currency || item.currency || "USD"} {li.unit_price.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} = {li.currency || item.currency || "USD"} {li.line_total.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                </li>
                              ))}
                            </ul>
                          </div>
                        )}
                      </div>
                    )}

                    {item.status === "pending" && (
                      <div style={{ display: "flex", gap: "8px", marginTop: "12px", borderTop: "1px solid var(--border-soft)", paddingTop: "12px" }}>
                        {canAuthorize ? (
                          <>
                            <button
                              className="btn btn-secondary"
                              style={{ color: "var(--danger)", fontSize: "12px" }}
                              disabled={busyId === item.id}
                              onClick={() => handleReject(item.id)}
                            >
                              {busyId === item.id ? "Working..." : "✕ Reject"}
                            </button>
                            <button
                              className="btn btn-secondary"
                              style={{ fontSize: "12px" }}
                              disabled={busyId === item.id}
                              onClick={() => {
                                setActionNotice(null);
                                setSelectedItem(item);
                                setEditAmount(item.amount);
                                setEditDelta("");
                                setEditJournalLines([
                                  { account_id: "", debit: "", credit: "" },
                                  { account_id: "", debit: "", credit: "" },
                                ]);
                                setEditLines(item.line_items ? item.line_items.map((l) => ({ ...l })) : []);
                                setEditNotes("");
                              }}
                            >
                              ✎ Modify
                            </button>
                            <button
                              className="btn btn-primary"
                              style={{ background: "var(--verified)", color: "#ffffff", marginLeft: "auto", fontSize: "12px" }}
                              disabled={busyId === item.id}
                              onClick={() => handleApprove(item.id)}
                            >
                              {busyId === item.id ? "Working..." : "✓ Approve & Execute"}
                            </button>
                          </>
                        ) : (
                          <span className="text-xs text-dim" style={{ fontStyle: "italic" }}>
                            Executive or Manager permissions required to approve/reject actions.
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                ))}

                <Pagination
                  currentPage={page}
                  totalItems={filteredItems.length}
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

      {/* Modify Modal */}
      {selectedItem && canAuthorize && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(0,0,0,0.6)",
            backdropFilter: "blur(4px)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 1000,
          }}
        >
          <div
            style={{
              background: "var(--surface)",
              border: "1px solid var(--border)",
              borderRadius: "12px",
              padding: "28px",
              width: "100%",
              maxWidth: "480px",
            }}
          >
            <h2 className="font-semibold text-lg" style={{ marginBottom: "16px" }}>Modify Action Parameters</h2>
            <form onSubmit={handleSaveEdit}>
              {selectedItem.title === "adjust_stock" ? (
                <div style={{ marginBottom: "16px" }}>
                  <label htmlFor="edit-delta" className="text-xs font-semibold uppercase text-faint" style={{ display: "block", marginBottom: "6px" }}>
                    Quantity Change (Delta)
                  </label>
                  <input
                    id="edit-delta"
                    type="number"
                    step="0.01"
                    required
                    placeholder="e.g. 5 or -3"
                    className="ai-cmd-input"
                    style={{ width: "100%", padding: "10px 14px", fontSize: "14px" }}
                    value={editDelta}
                    onChange={(e) => setEditDelta(e.target.value)}
                  />
                </div>
              ) : selectedItem.title === "post_journal_entry" ? (
                <div style={{ marginBottom: "16px", display: "flex", flexDirection: "column", gap: "8px" }}>
                  <label className="text-xs font-semibold uppercase text-faint">Journal Lines (Total Debit = Total Credit)</label>
                  {editJournalLines.map((jl, idx) => (
                    <div key={idx} style={{ display: "grid", gridTemplateColumns: "2fr 1fr 1fr", gap: "8px" }}>
                      <input
                        type="text"
                        placeholder="Account ID"
                        aria-label={`Account ID line ${idx + 1}`}
                        className="ai-cmd-input"
                        value={jl.account_id}
                        onChange={(e) => {
                          const next = [...editJournalLines];
                          next[idx] = { ...next[idx], account_id: e.target.value };
                          setEditJournalLines(next);
                        }}
                      />
                      <input
                        type="number"
                        step="0.01"
                        min="0"
                        placeholder="Debit"
                        aria-label={`Debit line ${idx + 1}`}
                        className="ai-cmd-input"
                        value={jl.debit}
                        onChange={(e) => {
                          const next = [...editJournalLines];
                          next[idx] = { ...next[idx], debit: e.target.value };
                          setEditJournalLines(next);
                        }}
                      />
                      <input
                        type="number"
                        step="0.01"
                        min="0"
                        placeholder="Credit"
                        aria-label={`Credit line ${idx + 1}`}
                        className="ai-cmd-input"
                        value={jl.credit}
                        onChange={(e) => {
                          const next = [...editJournalLines];
                          next[idx] = { ...next[idx], credit: e.target.value };
                          setEditJournalLines(next);
                        }}
                      />
                    </div>
                  ))}
                  <div className="text-xs text-dim">
                    Total Debit: {editJournalLines.reduce((s, l) => s + Number(l.debit || 0), 0).toFixed(2)} · Total Credit:{" "}
                    {editJournalLines.reduce((s, l) => s + Number(l.credit || 0), 0).toFixed(2)}
                  </div>
                </div>
              ) : editLines.length > 0 ? (
                <div style={{ marginBottom: "16px", display: "flex", flexDirection: "column", gap: "8px" }}>
                  <label className="text-xs font-semibold uppercase text-faint">Line Items (Qty & Unit Price)</label>
                  {editLines.map((li, idx) => (
                    <div key={idx} style={{ display: "grid", gridTemplateColumns: "2fr 1fr 1fr", gap: "8px", alignItems: "center" }}>
                      <span className="text-xs">{li.product_name || li.product_id || `Line ${idx + 1}`}</span>
                      <input
                        type="number"
                        step="0.01"
                        min="0"
                        aria-label={`Quantity line ${idx + 1}`}
                        className="ai-cmd-input"
                        value={li.quantity}
                        onChange={(e) => {
                          const next = [...editLines];
                          next[idx] = { ...next[idx], quantity: Number(e.target.value) };
                          setEditLines(next);
                        }}
                      />
                      <input
                        type="number"
                        step="0.01"
                        min="0"
                        aria-label={`Unit price line ${idx + 1}`}
                        className="ai-cmd-input"
                        value={li.unit_price}
                        onChange={(e) => {
                          const next = [...editLines];
                          next[idx] = { ...next[idx], unit_price: Number(e.target.value) };
                          setEditLines(next);
                        }}
                      />
                    </div>
                  ))}
                </div>
              ) : (
                <div style={{ marginBottom: "16px" }}>
                  <label className="text-xs font-semibold uppercase text-faint" style={{ display: "block", marginBottom: "6px" }}>
                    Adjusted Amount
                  </label>
                  <input
                    type="text"
                    className="ai-cmd-input"
                    style={{ width: "100%", padding: "10px 14px", fontSize: "14px" }}
                    value={editAmount}
                    onChange={(e) => setEditAmount(e.target.value)}
                  />
                </div>
              )}
              <div style={{ marginBottom: "20px" }}>
                <label className="text-xs font-semibold uppercase text-faint" style={{ display: "block", marginBottom: "6px" }}>
                  Executive Notes
                </label>
                <textarea
                  className="ai-cmd-input"
                  style={{ width: "100%", padding: "10px 14px", height: "80px", fontSize: "13px" }}
                  placeholder="Add note for audit log..."
                  value={editNotes}
                  onChange={(e) => setEditNotes(e.target.value)}
                />
              </div>
              {actionNotice && !actionNotice.ok && (
                <div role="alert" style={{ marginBottom: "12px", fontSize: "13px", color: "var(--danger)" }}>
                  {actionNotice.text}
                </div>
              )}
              <div style={{ display: "flex", gap: "12px", justifyContent: "flex-end" }}>
                <button type="button" className="btn btn-secondary" disabled={busyId === selectedItem.id} onClick={() => setSelectedItem(null)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={busyId === selectedItem.id}>
                  {busyId === selectedItem.id ? "Saving..." : "Save Adjustments"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </main>
  );
}
