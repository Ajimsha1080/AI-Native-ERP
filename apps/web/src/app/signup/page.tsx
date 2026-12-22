"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useAuth } from "../../lib/auth-context";
import { AuthCard, AuthField, AuthMessage, authButton, authForm, authLink } from "@/components/AuthCard";

export default function SignupPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [orgName, setOrgName] = useState("");
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const { signup } = useAuth();
  const router = useRouter();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);

    const res = await signup({
      email,
      password,
      organization_name: orgName,
      first_name: firstName,
      last_name: lastName,
    });

    setLoading(false);

    if (res.success) {
      router.push(res.requiresLogin ? "/login?registered=1" : "/");
      router.refresh();
    } else {
      setError(res.error || "Registration failed");
    }
  };

  return (
    <AuthCard
      title="Create your workspace"
      subtitle="Set up your company and invite your team later."
      footer={
        <>
          Already have an account?{" "}
          <Link href="/login" style={authLink}>Sign in</Link>
        </>
      }
    >
      {error && <AuthMessage kind="error">{error}</AuthMessage>}

      <form onSubmit={handleSubmit} style={authForm}>
        <AuthField id="org" label="Company name" type="text" placeholder="Acme Industrial Corp" autoComplete="organization" value={orgName} onChange={setOrgName} />

        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "12px" }}>
          <AuthField id="first" label="First name" type="text" placeholder="Alex" autoComplete="given-name" value={firstName} onChange={setFirstName} />
          <AuthField id="last" label="Last name" type="text" placeholder="Morgan" autoComplete="family-name" value={lastName} onChange={setLastName} />
        </div>

        <AuthField id="email" label="Work email" type="email" placeholder="alex@acme.com" autoComplete="email" value={email} onChange={setEmail} />
        <AuthField
          id="password"
          label="Password"
          type="password"
          placeholder="At least 8 characters"
          autoComplete="new-password"
          minLength={8}
          hint="Use 8 or more characters."
          value={password}
          onChange={setPassword}
        />

        <button type="submit" disabled={loading} className="ds-btn ds-btn-primary" style={authButton}>
          {loading ? "Creating workspace…" : "Create workspace"}
        </button>
      </form>
    </AuthCard>
  );
}
