"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { AuthProvider, useAuth } from "../lib/auth-context";
import { ConfirmProvider } from "./ds/ConfirmDialog";
import Sidebar from "./Sidebar";
import CommandPalette from "./CommandPalette";
import ChatWidget from "./ChatWidget";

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
    const saved = typeof window !== "undefined" ? window.localStorage.getItem("erp-theme") : null;
    if (saved === "dark" || saved === "light") {
      setTheme(saved);
      document.documentElement.setAttribute("data-theme", saved);
    }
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
      <div className="flex items-center gap-2">
        <button
          type="button"
          className="ds-btn ds-btn-ghost ds-btn-sm shell-mobile-btn"
          aria-label="Open navigation menu"
          onClick={onOpenMobile}
        >
          ☰
        </button>
        <nav aria-label="Breadcrumb" className="text-sm font-semibold" style={{ color: "var(--text)" }}>
          <span className="text-faint" style={{ fontWeight: 400 }}>Agentic ERP / </span>
          {routeBreadcrumb(pathname)}
        </nav>
      </div>

      <div className="flex items-center gap-2">
        <button
          type="button"
          className="ds-btn ds-btn-secondary ds-btn-sm"
          onClick={() => window.dispatchEvent(new Event("open-command-palette"))}
          aria-label="Open command search (Ctrl+K)"
        >
          <span>Search</span>
          <span className="mono text-xs text-faint">Ctrl+K</span>
        </button>
        <button
          type="button"
          className="ds-btn ds-btn-ghost ds-btn-sm"
          onClick={toggleTheme}
          aria-label={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
        >
          {theme === "light" ? "Dark" : "Light"}
        </button>
        {user && (
          <Link href="/settings" className="ds-btn ds-btn-ghost ds-btn-sm" title={user.email}>
            <span className="text-xs">{user.role ? user.role.charAt(0).toUpperCase() + user.role.slice(1) : "Account"}</span>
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
