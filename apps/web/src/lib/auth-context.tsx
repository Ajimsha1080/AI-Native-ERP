"use client";

import React, { createContext, useContext, useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import { getCsrfToken } from "./api-client";

export interface User {
  id?: string;
  email: string;
  organization_id?: string;
  full_name?: string;
  first_name?: string;
  last_name?: string;
  role?: string; // 'owner' | 'admin' | 'manager' | 'member' | 'viewer'
}

export function hasPermission(
  role?: string,
  allowedRoles: string[] = ["owner", "admin", "manager"]
): boolean {
  if (!role) return false;
  const current = role.toLowerCase();
  if (current === "owner" || current === "admin") return true;
  return allowedRoles.map((r) => r.toLowerCase()).includes(current);
}

export function isViewer(role?: string): boolean {
  return role?.toLowerCase() === "viewer";
}

interface AuthContextType {
  user: User | null;
  isLoading: boolean;
  login: (email: string, pass: string, otp?: string) => Promise<{ success: boolean; error?: string; mfaRequired?: boolean }>;
  signup: (data: { email: string; password: string; organization_name: string; first_name?: string; last_name?: string }) => Promise<{ success: boolean; error?: string; requiresLogin?: boolean }>;
  logout: () => Promise<void>;
  refreshToken: () => Promise<boolean>;
  canPerform: (allowedRoles?: string[]) => boolean;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const router = useRouter();

  const checkAuth = async (attempt = 0) => {
    const waits = [1500, 3000, 6000];
    let retrying = false;
    try {
      const res = await fetch("/api/auth/me", { credentials: "include" });
      if (res.ok) {
        const data = await res.json();
        setUser(data.user);
      } else if ((res.status === 429 || res.status >= 500) && attempt < waits.length) {
        retrying = true;
        window.setTimeout(() => checkAuth(attempt + 1), waits[attempt]);
      } else if (res.status === 401) {
        setUser(null);
      }
    } catch {
      if (attempt < waits.length) {
        retrying = true;
        window.setTimeout(() => checkAuth(attempt + 1), waits[attempt]);
      }
    } finally {
      if (!retrying) {
        setIsLoading(false);
      }
    }
  };

  useEffect(() => {
    checkAuth();
  }, []);

  const login = async (email: string, pass: string, otp?: string) => {
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password: pass, otp }),
      });

      const data = await res.json();
      if (!res.ok) {
        return { success: false, error: data.error || "Login failed", mfaRequired: Boolean(data.mfa_required) };
      }

      setUser(data.user);
      return { success: true };
    } catch (err: any) {
      return { success: false, error: err.message || "Network error" };
    }
  };

  const signup = async (formData: { email: string; password: string; organization_name: string; first_name?: string; last_name?: string }) => {
    try {
      const res = await fetch("/api/auth/signup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(formData),
      });

      const data = await res.json();
      if (!res.ok) {
        return { success: false, error: data.error || "Signup failed" };
      }

      if (!data.requires_login) {
        await checkAuth(); // The role comes from the API
      }
      return { success: true, requiresLogin: Boolean(data.requires_login) };
    } catch (err: any) {
      return { success: false, error: err.message || "Network error" };
    }
  };

  const logout = async () => {
    try {
      const csrf = getCsrfToken();
      await fetch("/api/auth/logout", {
        method: "POST",
        credentials: "include",
        headers: csrf ? { "X-CSRF-Token": csrf } : {},
      });
    } finally {
      setUser(null);
      router.push("/login");
    }
  };

  const refreshToken = async () => {
    try {
      const csrf = getCsrfToken();
      const res = await fetch("/api/auth/refresh", {
        method: "POST",
        credentials: "include",
        headers: csrf ? { "X-CSRF-Token": csrf } : {},
      });
      return res.ok;
    } catch {}
    return false;
  };

  const canPerform = (allowedRoles: string[] = ["owner", "admin", "manager"]) => {
    return hasPermission(user?.role, allowedRoles);
  };

  return (
    <AuthContext.Provider value={{ user, isLoading, login, signup, logout, refreshToken, canPerform }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
}
