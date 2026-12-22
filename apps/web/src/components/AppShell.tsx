"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { AuthProvider, useAuth } from "../lib/auth-context";
import { ConfirmProvider } from "./ds/ConfirmDialog";
import Sidebar from "./Sidebar";
import CommandPalette from "./CommandPalette";
import ChatWidget from "./ChatWidget";
import { Icon } from "./Icon";

const STANDALONE_PATHS = new Set([
  "/login",
  "/signup",
  "/forgot-password",
  "/reset-password",
  "/verify",
  "/terms",
  "/privacy",
  "/dev/components",
]);

function routeBreadcrumb(pathname: string): string {
  if (pathname === "/") return "Overview";
  const seg = pathname.split("/").filter(Boolean)[0] || "Overview";
  return seg.charAt(0).toUpperCase() + seg.slice(1).replaceAll("-", " ");
}

function TopBar({ onOpenMobile }: { onOpenMobile: () => void }) {
  const pathname = usePathname();
  const { user } = useAuth();
  const [theme, setTheme] = useState<"light" | "dark">("light");

  useEffect(() => {
    // The inline script in layout.tsx already applied the saved theme before paint.
    const current = document.documentElement.getAttribute("data-theme");
    if (current === "dark" || current === "light") setTheme(current);
  }, []);

  const toggleTheme = () => {
    const next = theme === "light" ? "dark" : "light";
    setTheme(next);
    document.documentElement.setAttribute("data-theme", next);
    try {
      window.localStorage.setItem("erp-theme", next);
    } catch {
      // ignore storage errors
    }
  };

  return (
    <header className="shell-topbar">
      <div className="flex items-center gap-2" style={{ minWidth: 0 }}>
        <button
          type="button"
          className="ds-btn ds-btn-ghost ds-btn-icon shell-mobile-btn"
          aria-label="Open navigation menu"
          onClick={onOpenMobile}
        >
          <Icon name="menu" />
        </button>
        <nav aria-label="Breadcrumb" className="crumbs">
          <span className="crumbs-root">Workspace</span>
          <span className="crumbs-sep" aria-hidden="true">/</span>
          <span className="crumbs-current" aria-current="page">{routeBreadcrumb(pathname)}</span>
        </nav>
      </div>

      <div className="flex items-center gap-1">
        <button
          type="button"
          className="ds-btn ds-btn-ghost ds-btn-sm"
          onClick={() => window.dispatchEvent(new Event("open-command-palette"))}
          aria-label="Open command search (Ctrl+K)"
        >
          <Icon name="search" size={15} />
          <span className="topbar-search-label kbd">Ctrl K</span>
        </button>
        <button
          type="button"
          className="ds-btn ds-btn-ghost ds-btn-icon"
          onClick={toggleTheme}
          aria-label={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
          title={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
        >
          <Icon name={theme === "light" ? "moon" : "sun"} />
        </button>
        {user && (
          <Link href="/settings" className="ds-btn ds-btn-ghost ds-btn-sm" title={user.email} style={{ paddingLeft: 4 }}>
            <span className="avatar" style={{ width: 24, height: 24, fontSize: 10 }} aria-hidden="true">
              {user.email ? user.email.slice(0, 2).toUpperCase() : "US"}
            </span>
            <span className="text-xs topbar-search-label">{user.role ? user.role.charAt(0).toUpperCase() + user.role.slice(1) : "Account"}</span>
          </Link>
        )}
      </div>
    </header>
  );
}

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const isStandalonePage = STANDALONE_PATHS.has(pathname);
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  return (
    <AuthProvider>
      <ConfirmProvider>
        {isStandalonePage ? (
          <main>{children}</main>
        ) : (
          <div className={`shell ${collapsed ? "shell-collapsed" : ""}`}>
            <Sidebar
              collapsed={collapsed}
              mobileOpen={mobileOpen}
              onCloseMobile={() => setMobileOpen(false)}
              onToggleCollapse={() => setCollapsed((c) => !c)}
            />
            <div className="shell-body">
              <TopBar onOpenMobile={() => setMobileOpen(true)} />
              {children}
            </div>
            <CommandPalette />
            {pathname !== "/" && <ChatWidget />}
          </div>
        )}
      </ConfirmProvider>
    </AuthProvider>
  );
}
