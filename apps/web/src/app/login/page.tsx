"use client";

import { useState, Suspense } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { useAuth } from "../../lib/auth-context";

function LoginForm() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [otp, setOtp] = useState("");
  const [needsCode, setNeedsCode] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const { login } = useAuth();
  const router = useRouter();
  const searchParams = useSearchParams();
  // Only paths of this site: "//host" and "/\\host" would lead to another one
  const requested = searchParams.get("redirect") || "/";
  const redirect = /^\/(?![/\\])/.test(requested) ? requested : "/";

  const handleLogin = async (loginEmail: string, loginPass: string) => {
    setError(null);
    setLoading(true);

    const res = await login(loginEmail, loginPass, otp || undefined);
    setLoading(false);

    if (res.success) {
      router.push(redirect);
      router.refresh();
    } else {
      setNeedsCode(Boolean(res.mfaRequired));
      setOtp("");
      setError(res.error || "Invalid email or password");
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    await handleLogin(email, password);
  };

  return (
    <div style={{ minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center", background: "var(--bg)", padding: "24px" }}>
      <div className="panel" style={{ width: "100%", maxWidth: "440px", padding: "36px", borderRadius: "16px", boxShadow: "0 20px 40px rgba(0,0,0,0.15)" }}>
        <div style={{ textAlign: "center", marginBottom: "28px" }}>
          <div style={{ width: "52px", height: "52px", borderRadius: "14px", background: "var(--ai-core)", margin: "0 auto 14px auto", display: "flex", alignItems: "center", justifyContent: "center", color: "#fff", fontWeight: 700, fontSize: "22px", boxShadow: "0 8px 24px rgba(99,102,241,0.3)" }}>
            ⚡
          </div>
          <h1 style={{ fontSize: "22px", fontWeight: 700, margin: "0 0 6px 0" }}>Sign In to Agentic ERP</h1>
          <p style={{ fontSize: "13px", color: "var(--text-dim)", margin: 0 }}>Autonomous Multi-Agent Enterprise Platform</p>
        </div>

        {error && (
          <div style={{ background: "rgba(240, 85, 91, 0.1)", border: "1px solid var(--danger)", color: "var(--danger)", padding: "12px 14px", borderRadius: "8px", fontSize: "13px", marginBottom: "20px" }}>
            {error}
          </div>
        )}

        

        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
          <div>
            <label style={{ display: "block", fontSize: "12px", fontWeight: 600, color: "var(--text-faint)", textTransform: "uppercase", marginBottom: "6px" }}>
              Work Email
            </label>
            <input
              type="email"
              required
              className="ai-cmd-input"
              style={{ width: "100%", padding: "12px 14px", fontSize: "14px", borderRadius: "8px" }}
              placeholder="name@company.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>

          <div>
            <label style={{ display: "block", fontSize: "12px", fontWeight: 600, color: "var(--text-faint)", textTransform: "uppercase", marginBottom: "6px" }}>
              Password
            </label>
            <input
              type="password"
              required
              className="ai-cmd-input"
              style={{ width: "100%", padding: "12px 14px", fontSize: "14px", borderRadius: "8px" }}
              placeholder="••••••••••••"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>

          {needsCode && (
            <div>
              <label htmlFor="otp" style={{ display: "block", fontSize: "12px", fontWeight: 600, color: "var(--text-faint)", textTransform: "uppercase", marginBottom: "6px" }}>
                Authenticator or recovery code
              </label>
              <input
                id="otp"
                required
                autoFocus
                autoComplete="one-time-code"
                className="ai-cmd-input"
                style={{ width: "100%", padding: "12px 14px", fontSize: "14px", borderRadius: "8px" }}
                value={otp}
                onChange={(e) => setOtp(e.target.value)}
              />
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="btn btn-primary"
            style={{ width: "100%", padding: "12px", fontSize: "14px", fontWeight: 600, marginTop: "8px", background: "var(--ai-core)" }}
          >
            {loading ? "Signing in..." : "Sign In →"}
          </button>
        </form>

        {searchParams.get("registered") && !error && (
          <p role="status" style={{ marginTop: "20px", fontSize: "13px", color: "var(--verified)" }}>
            Your workspace is ready. Please open the link in the email we sent you, then sign in.
          </p>
        )}

        <div style={{ marginTop: "20px", textAlign: "center", fontSize: "13px" }}>
          <Link href="/forgot-password" style={{ color: "var(--ai-core)", fontWeight: 600, textDecoration: "none" }}>
            Forgot your password?
          </Link>
        </div>

        <div style={{ marginTop: "12px", textAlign: "center", fontSize: "13px", color: "var(--text-dim)" }}>
          Don&apos;t have an enterprise workspace?{" "}
          <Link href="/signup" style={{ color: "var(--ai-core)", fontWeight: 600, textDecoration: "none" }}>
            Create one
          </Link>
        </div>
      </div>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={<div style={{ minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center" }}>Loading...</div>}>
      <LoginForm />
    </Suspense>
  );
}
