"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { AuthCard, AuthField, AuthMessage, authButton, authForm, authLink } from "@/components/AuthCard";
import { apiClient } from "@/lib/api-client";

/** Also the page where an invited user chooses the first password. */
function ResetPasswordForm() {
  const token = useSearchParams().get("token");
  const [password, setPassword] = useState("");
  const [repeated, setRepeated] = useState("");
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (password !== repeated) {
      setError("The two passwords are not the same.");
      return;
    }
    setError(null);
    setLoading(true);
    try {
      await apiClient.post("/api/v1/auth/reset-password", { token, new_password: password });
      setDone(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The password could not be saved.");
    } finally {
      setLoading(false);
    }
  };

  if (done) {
    return (
      <>
        <AuthMessage kind="success">Your password is saved. You can sign in now.</AuthMessage>
        <Link href="/login" style={authLink}>Go to sign in</Link>
      </>
    );
  }
  if (!token) {
    return (
      <>
        <AuthMessage kind="error">This link is incomplete. Please open the link from the email again.</AuthMessage>
        <Link href="/forgot-password" style={authLink}>Request a new link</Link>
      </>
    );
  }
  return (
    <>
      {error && <AuthMessage kind="error">{error}</AuthMessage>}
      <form onSubmit={submit} style={authForm}>
        <AuthField id="password" label="New password" type="password" autoComplete="new-password" minLength={8} value={password} onChange={setPassword} />
        <AuthField id="repeated" label="Repeat password" type="password" autoComplete="new-password" minLength={8} value={repeated} onChange={setRepeated} />
        <button type="submit" disabled={loading} className="btn btn-primary" style={authButton}>
          {loading ? "Saving..." : "Save password"}
        </button>
      </form>
      {error && (
        <div style={{ marginTop: "20px", textAlign: "center", fontSize: "13px" }}>
          <Link href="/forgot-password" style={authLink}>Request a new link</Link>
        </div>
      )}
    </>
  );
}

export default function ResetPasswordPage() {
  return (
    <AuthCard title="Choose a password" subtitle="It replaces your previous password and ends all sessions">
      <Suspense fallback={null}>
        <ResetPasswordForm />
      </Suspense>
    </AuthCard>
  );
}
