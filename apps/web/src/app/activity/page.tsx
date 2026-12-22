"use client";

import { apiClient } from "../../lib/api-client";
import { useAuth } from "../../lib/auth-context";
import { Pagination } from "../../components/Pagination";
import { EmptyState } from "../../components/EmptyState";
import { ErrorState } from "../../components/ErrorState";
import { RoleBadge } from "../../components/RoleBadge";
import { useState, useEffect, useMemo, useCallback } from "react";
import { useRouter } from "next/navigation";

export default function ActivityPage() {
  const router = useRouter();
  const { user, canPerform } = useAuth();
  const isOperator = canPerform(["owner", "admin", "manager"]);

  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [searchQuery, setSearchQuery] = useState("");
  const [agentFilter, setAgentFilter] = useState("all");

  // Pagination State
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState(5);

  const loadActivityData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.get("/api/v1/dashboard/activity");
      if (res && res.activities) {
        setData(res);
      } else {
        setData({ activities: [] });
      }
    } catch (err: any) {
      setError(err?.message || "Failed to load live agent activity feed");
      setData({ activities: [] });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadActivityData();
  }, [loadActivityData]);

  const activities = data?.activities || [];
  const filteredActivities = useMemo(() => {
    return activities.filter((act: any) => {
      const matchesSearch = act.title.toLowerCase().includes(searchQuery.toLowerCase()) ||
                            act.description.toLowerCase().includes(searchQuery.toLowerCase()) ||
                            act.agent.toLowerCase().includes(searchQuery.toLowerCase());
      const matchesAgent = agentFilter === "all" ? true : act.agent === agentFilter;
      return matchesSearch && matchesAgent;
    });
  }, [activities, searchQuery, agentFilter]);

  const totalFiltered = filteredActivities.length;
  const paginatedActivities = useMemo(() => {
    const start = (currentPage - 1) * pageSize;
    return filteredActivities.slice(start, start + pageSize);
  }, [filteredActivities, currentPage, pageSize]);


  const handleActionNavigate = (action: string) => {
    const lower = (action || '').toLowerCase();
    if (lower.includes('approv') || lower.includes('review')) {
      router.push('/approvals');
    } else if (lower.includes('po') || lower.includes('procure') || lower.includes('rfp')) {
      router.push('/procurement');
    } else if (lower.includes('invoice') || lower.includes('payment') || lower.includes('ledger')) {
      router.push('/finance');
    } else if (lower.includes('stock') || lower.includes('sku') || lower.includes('inventor')) {
      router.push('/inventory');
    } else {
      router.push('/?query=' + encodeURIComponent(action));
    }
  };

  return (
    <main className="main">
      <div className="content page-content">
        <header className="page-head">
          <div>
            <div className="page-head-title">
              <h1>Agent activity</h1>
              <RoleBadge role={user?.role} />
            </div>
            <p className="page-head-sub">Everything your agents looked up, proposed and changed.</p>
          </div>
          <div className="page-head-actions">
            <button type="button" onClick={loadActivityData} className="ds-btn ds-btn-secondary ds-btn-md">
              Refresh
            </button>
          </div>
        </header>

        
        {error && <ErrorState message={error} onRetry={loadActivityData} />}

        {/* Toolbar */}
        <div className="toolbar">
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
            <label htmlFor="activity-agent-filter" className="sr-only">Filter by agent</label>
            <select
              id="activity-agent-filter"
              value={agentFilter}
              onChange={(e) => { setAgentFilter(e.target.value); setCurrentPage(1); }}
              className="ds-input"
              style={{ height: 34, width: 'auto', minWidth: 200 }}
            >
              <option value="all">All Agents ({activities.length})</option>
              <option value="Finance Agent">Finance Agent</option>
              <option value="Inventory Agent">Inventory Agent</option>
              <option value="Procurement Agent">Procurement Agent</option>
              <option value="Sales Agent">Sales Agent</option>
              <option value="Operations Agent">Operations Agent</option>
              <option value="Compliance Agent">Compliance Agent</option>
            </select>
          </div>

          <div className="search-field">
            <input 
              type="text"
              className="ds-input"
              aria-label="Search activity"
              placeholder="Search activity…"
              value={searchQuery}
              onChange={(e) => { setSearchQuery(e.target.value); setCurrentPage(1); }}
            />
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" style={{ position: 'absolute', left: '10px', top: '50%', transform: 'translateY(-50%)', color: 'var(--text-faint)' }}>
              <path d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/>
            </svg>
          </div>
        </div>

        {loading ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '16px', maxWidth: '800px' }}>
            <div className="skeleton" style={{ height: '120px', borderRadius: '12px' }}></div>
            <div className="skeleton" style={{ height: '120px', borderRadius: '12px' }}></div>
            <div className="skeleton" style={{ height: '120px', borderRadius: '12px' }}></div>
          </div>
        ) : paginatedActivities.length === 0 ? (
          <EmptyState 
            icon="⚡"
            title="No Activity Found"
            description={searchQuery ? `No agent actions matching "${searchQuery}".` : "No activity recorded for this filter."}
          />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '16px', maxWidth: '800px' }}>
            {paginatedActivities.map((act: any, i: number) => (
              <div 
                key={i} 
                className="panel"
                style={{ 
                  padding: '20px', 
                  borderRadius: '12px', 
                  borderLeft: `4px solid ${act.type === 'warning' ? 'var(--pending)' : (act.type === 'danger' ? 'var(--danger)' : 'var(--verified)')}` 
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '8px' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                    <span className="badge ai">{act.agent}</span>
                    <span className="text-faint text-xs mono">{act.time}</span>
                  </div>
                </div>
                <h4 className="font-semibold text-base mb-1">{act.title}</h4>
                <p className="text-sm text-dim mb-3">{act.description}</p>
                {isOperator ? (
                  <button onClick={() => handleActionNavigate(act.action)} className="btn btn-secondary text-xs">
                    {act.action} →
                  </button>
                ) : (
                  <span className="text-xs text-dim" style={{ fontStyle: 'italic' }}>View-only log entry</span>
                )}
              </div>
            ))}

            <Pagination 
              currentPage={currentPage}
              totalItems={totalFiltered}
              pageSize={pageSize}
              onPageChange={setCurrentPage}
              onPageSizeChange={setPageSize}
              pageSizeOptions={[5, 10, 20]}
            />
          </div>
        )}

      </div>
    </main>
  );
}
