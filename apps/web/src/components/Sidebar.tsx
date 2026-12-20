"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useAuth } from "../lib/auth-context";

interface NavItem {
  href: string;
  label: string;
  icon: string;
}

function NavIcon({ name }: { name: string }) {
  const paths: Record<string, string> = {
    home: "M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1v-9.5z",
    bot: "M12 2v4m-6 6h12a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2zm3 4h.01M15 16h.01",
    activity: "M3 12h4l3-7 4 14 3-7h4",
    check: "M9 12l2 2 4-4m6 2a9 9 0 1 1-18 0 9 9 0 0 1 18 0z",
    wallet: "M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7zm14 5h.01",
    cart: "M6 6h15l-1.5 9h-12L6 6zm0 0L5 3H2m7 17a1 1 0 1 0 0-2 1 1 0 0 0 0 2zm9 0a1 1 0 1 0 0-2 1 1 0 0 0 0 2z",
    box: "M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3zm0 9l8-4.5M12 12v9M12 12L4 7.5",
    truck: "M3 7h11v9H3V7zm11 3h4l3 3v3h-7v-6zM7 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4zm10 0a2 2 0 1 0 0-4 2 2 0 0 0 0 4z",
    layers: "M12 3l9 4.5-9 4.5-9-4.5L12 3zm-9 9l9 4.5 9-4.5M3 16.5l9 4.5 9-4.5",
    users: "M16 11a4 4 0 1 0-8 0 4 4 0 0 0 8 0zm-11 9a7 7 0 0 1 14 0",
    plug: "M9 3v5m6-5v5M7 8h10v3a5 5 0 0 1-10 0V8zm5 8v5",
    book: "M4 5a2 2 0 0 1 2-2h12v18H6a2 2 0 0 1-2-2V5zm4 4h6",
    card: "M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7zm0 3h18",
    shield: "M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3z",
    list: "M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01",
    settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zm8-3a8 8 0 0 1-.2 1.8l2 1.5-2 3.4-2.3-.9a8 8 0 0 1-3 1.7l-.4 2.5h-4l-.4-2.5a8 8 0 0 1-3-1.7l-2.3.9-2-3.4 2-1.5A8 8 0 0 1 4 12c0-.6.1-1.2.2-1.8l-2-1.5 2-3.4 2.3.9a8 8 0 0 1 3-1.7l.4-2.5h4l.4 2.5a8 8 0 0 1 3 1.7l2.3-.9 2 3.4-2 1.5c.1.6.2 1.2.2 1.8z",
    lock: "M6 11h12a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-8a1 1 0 0 1 1-1zm2 0V8a4 4 0 1 1 8 0v3",
  };
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path d={paths[name] || paths.box} />
    </svg>
  );
}

interface SidebarProps {
  collapsed?: boolean;
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
  onToggleCollapse?: () => void;
}

export default function Sidebar({
  collapsed = false,
  mobileOpen = false,
  onCloseMobile,
  onToggleCollapse,
}: SidebarProps) {
  const pathname = usePathname();
  const { user, logout, canPerform } = useAuth();
  const isAdmin = canPerform(["owner", "admin"]);
  const canManage = canPerform(["owner", "admin", "manager"]);
  const roleLabel = user?.role
    ? user.role.charAt(0).toUpperCase() + user.role.slice(1).toLowerCase()
    : "Signed in";

  const renderGroup = (label: string, items: NavItem[]) => (
    <div className="nav-group" key={label}>
      <div className="nav-label">{label}</div>
      {items.map((item) => {
        const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
        return (
          <Link
            key={item.href}
            href={item.href}
            className={`nav-item ${active ? "active" : ""}`}
            title={collapsed ? item.label : undefined}
            onClick={onCloseMobile}
          >
            <NavIcon name={item.icon} />
            <span className="nav-text">{item.label}</span>
          </Link>
        );
      })}
    </div>
  );

  return (
    <>
      <div className={`shell-backdrop ${mobileOpen ? "open" : ""}`} onClick={onCloseMobile} />
      <aside
        className={`sidebar ${collapsed ? "sidebar-collapsed" : ""} ${mobileOpen ? "sidebar-mobile-open" : ""}`}
        aria-label="Primary navigation"
      >
        <div className="brand" style={{ justifyContent: collapsed ? "center" : "space-between" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "10px", minWidth: 0 }}>
            <div className="brand-mark" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none" width="16" height="16">
                <path d="M12 3L4 7v10l8 4 8-4V7l-8-4z" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
              </svg>
            </div>
            <div className="brand-name">Agentic ERP</div>
          </div>
          {onToggleCollapse && !mobileOpen && (
            <button
              type="button"
              onClick={onToggleCollapse}
              className="ds-btn ds-btn-ghost ds-btn-sm"
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            >
              {collapsed ? "›" : "‹"}
            </button>
          )}
        </div>

        <nav style={{ flex: 1, overflowY: "auto" }}>
          {renderGroup("AI Workspace", [
            { href: "/", label: "Overview", icon: "home" },
            { href: "/agents", label: "Agents", icon: "bot" },
            { href: "/activity", label: "Agent Activity", icon: "activity" },
            { href: "/approvals", label: "Approvals", icon: "check" },
          ])}
          {renderGroup("Business", [
            { href: "/finance", label: "Finance", icon: "wallet" },
            { href: "/sales", label: "Sales", icon: "cart" },
            { href: "/inventory", label: "Inventory", icon: "box" },
            { href: "/procurement", label: "Procurement", icon: "truck" },
            { href: "/operations", label: "Operations", icon: "layers" },
            { href: "/hr", label: "People", icon: "users" },
          ])}
          {renderGroup("Data & Integration", [
            ...(canManage ? [{ href: "/connectors", label: "Integrations", icon: "plug" }] : []),
            { href: "/knowledge", label: "Knowledge Base", icon: "book" },
          ])}
          {renderGroup("Administration", [
            ...(isAdmin
              ? [
                  { href: "/billing", label: "Billing & Plans", icon: "card" },
                  { href: "/admin", label: "Admin Console", icon: "shield" },
                  { href: "/security", label: "Security", icon: "lock" },
                  { href: "/audit", label: "Audit Logs", icon: "list" },
                ]
              : []),
            { href: "/settings", label: "Settings", icon: "settings" },
          ])}
        </nav>

        <div style={{ padding: "12px", borderTop: "1px solid var(--border-soft)", background: "var(--surface)" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "10px", marginBottom: "8px", justifyContent: collapsed ? "center" : "flex-start" }}>
            <div
              style={{
                width: "30px",
                height: "30px",
                borderRadius: "50%",
                background: "var(--accent)",
                color: "#FFFFFF",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontWeight: 600,
                fontSize: "11px",
                flexShrink: 0,
              }}
              aria-hidden="true"
            >
              {user?.email ? user.email.slice(0, 2).toUpperCase() : "US"}
            </div>
            <div className="user-meta" style={{ overflow: "hidden", minWidth: 0 }}>
              <div style={{ fontSize: "12px", fontWeight: 600, color: "var(--text)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                {user?.email || "Not signed in"}
              </div>
              <div style={{ fontSize: "11px", color: "var(--text-faint)" }}>{roleLabel}</div>
            </div>
          </div>
          {!collapsed && (
            <button
              type="button"
              onClick={() => logout()}
              className="ds-btn ds-btn-secondary ds-btn-sm"
              style={{ width: "100%", color: "var(--danger)" }}
            >
              Sign out
            </button>
          )}
        </div>
      </aside>
    </>
  );
}
