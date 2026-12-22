"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useAuth } from "../lib/auth-context";
import { Icon } from "./Icon";

interface NavItem {
  href: string;
  label: string;
  icon: string;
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
            <Icon name={item.icon} />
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
              <svg viewBox="0 0 24 24" fill="none" width="14" height="14">
                <path d="M12 3L4 7v10l8 4 8-4V7l-8-4z" stroke="currentColor" strokeWidth="2.2" strokeLinejoin="round" />
                <path d="M4 7l8 4 8-4M12 11v10" stroke="currentColor" strokeWidth="2.2" strokeLinejoin="round" opacity="0.55" />
              </svg>
            </div>
            <div className="brand-name">Agentic ERP</div>
          </div>
          {onToggleCollapse && !mobileOpen && !collapsed && (
            <button
              type="button"
              onClick={onToggleCollapse}
              className="ds-btn ds-btn-ghost ds-btn-icon"
              aria-label="Collapse sidebar"
              title="Collapse sidebar"
            >
              <Icon name="panelLeft" />
            </button>
          )}
        </div>

        {collapsed && onToggleCollapse && !mobileOpen && (
          <button
            type="button"
            onClick={onToggleCollapse}
            className="nav-item"
            style={{ width: "calc(100% - 16px)", justifyContent: "center", marginBottom: 8 }}
            aria-label="Expand sidebar"
            title="Expand sidebar"
          >
            <Icon name="panelLeft" />
          </button>
        )}

        <button
          type="button"
          className="sidebar-search"
          onClick={() => window.dispatchEvent(new Event("open-command-palette"))}
          aria-label="Search and run commands (Ctrl+K)"
          title={collapsed ? "Search (Ctrl+K)" : undefined}
        >
          <Icon name="search" size={15} />
          <span>Search</span>
          <span className="kbd">Ctrl K</span>
        </button>

        <nav style={{ flex: 1, overflowY: "auto" }} aria-label="Sections">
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

        <div className="sidebar-footer">
          <div className="user-chip">
            <Link
              href="/settings"
              onClick={onCloseMobile}
              style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0, flex: 1, justifyContent: collapsed ? "center" : "flex-start" }}
              title={collapsed ? user?.email || "Account" : undefined}
            >
              <span className="avatar" aria-hidden="true">
                {user?.email ? user.email.slice(0, 2).toUpperCase() : "US"}
              </span>
              <span className="user-meta" style={{ overflow: "hidden", minWidth: 0 }}>
                <span style={{ display: "block", fontSize: 12.5, fontWeight: 500, color: "var(--text)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {user?.email || "Not signed in"}
                </span>
                <span style={{ display: "block", fontSize: 11, color: "var(--text-faint)" }}>{roleLabel}</span>
              </span>
            </Link>
            <button
              type="button"
              onClick={() => logout()}
              className="ds-btn ds-btn-ghost ds-btn-icon"
              aria-label="Sign out"
              title="Sign out"
            >
              <Icon name="logout" size={15} />
            </button>
          </div>
        </div>
      </aside>
    </>
  );
}
