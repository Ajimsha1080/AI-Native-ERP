"use client";

import Link from "next/link";
import { useState } from "react";
import { AuthCard, AuthField, AuthMessage, authButton, authForm, authLink } from "@/components/AuthCard";
import { apiClient } from "@/lib/api-client";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      await apiClient.post("/api/v1/auth/forgot-password", { email });
      setSent(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The request failed. Please try again.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthCard title="Forgot your password?" subtitle="We will email you a link to choose a new one">
      {error && <AuthMessage kind="error">{error}</AuthMessage>}
      {sent ? (
        <AuthMessage kind="success">
          If an account exists for {email}, a link is on its way. It works for 60 minutes.
        </AuthMessage>
      ) : (
        <form onSubmit={submit} style={authForm}>
          <AuthField id="email" label="Work email" type="email" autoComplete="email" value={email} onChange={setEmail} />
          <button type="submit" disabled={loading} className="btn btn-primary" style={authButton}>
            {loading ? "Sending..." : "Send link"}
          </button>
        </form>
      )}
      <div style={{ marginTop: "20px", textAlign: "center", fontSize: "13px" }}>
        <Link href="/login" style={authLink}>Back to sign in</Link>
      </div>
    </AuthCard>
  );
}
