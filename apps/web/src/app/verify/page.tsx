"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { AuthCard, AuthMessage, authButton, authLink } from "@/components/AuthCard";
import { apiClient } from "@/lib/api-client";

/**
 * Verification needs a click: mail scanners open links in emails, and the token works only once.
 */
function VerifyEmail() {
  const token = useSearchParams().get("token");
  const [state, setState] = useState<"ready" | "loading" | "done">("ready");
  const [error, setError] = useState<string | null>(null);

  const verify = async () => {
    setError(null);
    setState("loading");
    try {
      await apiClient.post("/api/v1/auth/verify-email", { token });
      setState("done");
    } catch (err) {
      setError(err instanceof Error ? err.message : "The address could not be verified.");
      setState("ready");
    }
  };

  if (!token) {
    return <AuthMessage kind="error">This link is incomplete. Please open the link from the email again.</AuthMessage>;
  }
  if (state === "done") {
    return (
      <>
        <AuthMessage kind="success">Your email address is verified.</AuthMessage>
        <Link href="/login" style={authLink}>Go to sign in</Link>
      </>
    );
  }
  return (
    <>
      {error && (
        <AuthMessage kind="error">
          {error} If the link has expired, a <Link href="/forgot-password" style={authLink}>password reset</Link> also
          verifies your address.
        </AuthMessage>
      )}
      <button onClick={verify} disabled={state === "loading"} className="btn btn-primary" style={authButton}>
        {state === "loading" ? "Verifying..." : "Verify my email address"}
      </button>
    </>
  );
}

export default function VerifyPage() {
  return (
    <AuthCard title="Verify your email address" subtitle="One click activates your account">
      <Suspense fallback={null}>
        <VerifyEmail />
      </Suspense>
    </AuthCard>
  );
}
