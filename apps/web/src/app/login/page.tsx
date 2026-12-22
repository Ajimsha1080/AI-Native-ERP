"use client";

import { useState, Suspense } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { useAuth } from "../../lib/auth-context";
import { AuthCard, AuthField, AuthMessage, authButton, authForm, authLink } from "@/components/AuthCard";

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
    <AuthCard
      title="Welcome back"
      subtitle="Sign in to your Agentic ERP workspace."
      footer={
        <>
          Don&apos;t have a workspace?{" "}
          <Link href="/signup" style={authLink}>Create one</Link>
        </>
      }
    >
      {error && <AuthMessage kind="error">{error}</AuthMessage>}
      {searchParams.get("registered") && !error && (
        <AuthMessage kind="success">
          Your workspace is ready. Open the link in the email we sent you, then sign in.
        </AuthMessage>
      )}

      <form onSubmit={handleSubmit} style={authForm}>
        <AuthField id="email" label="Work email" type="email" placeholder="name@company.com" autoComplete="email" value={email} onChange={setEmail} />

        <div className="ds-field">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
            <label htmlFor="password" className="auth-label">Password</label>
            <Link href="/forgot-password" style={{ ...authLink, fontSize: 12 }}>Forgot password?</Link>
          </div>
          <input
            id="password"
            type="password"
            required
            autoComplete="current-password"
            className="ds-input auth-input"
            placeholder="••••••••••••"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </div>

        {needsCode && (
          <AuthField
            id="otp"
            label="Authenticator or recovery code"
            type="text"
            inputMode="numeric"
            autoFocus
            autoComplete="one-time-code"
            value={otp}
            onChange={setOtp}
          />
        )}

        <button type="submit" disabled={loading} className="ds-btn ds-btn-primary" style={authButton}>
          {loading ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </AuthCard>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={<div className="auth-shell" />}>
      <LoginForm />
    </Suspense>
  );
}
