"use client";

import { usePathname } from "next/navigation";
import { AuthProvider } from "../lib/auth-context";
import Sidebar from "./Sidebar";
import CommandPalette from "./CommandPalette";
import ChatWidget from "./ChatWidget";

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const isStandalonePage =
    pathname === "/login" ||
    pathname === "/signup" ||
    pathname === "/forgot-password" ||
    pathname === "/reset-password" ||
    pathname === "/verify" ||
    pathname === "/terms" ||
    pathname === "/privacy" ||
    pathname === "/dev/components";

  return (
    <AuthProvider>
      {isStandalonePage ? (
        <main>{children}</main>
      ) : (
        <div className="shell">
          <Sidebar />
          {children}
          <CommandPalette />
          <ChatWidget />
        </div>
      )}
    </AuthProvider>
  );
}
