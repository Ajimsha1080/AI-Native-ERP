"use client"; // Error boundaries must be Client Components

import { useEffect } from "react";
import Link from "next/link";
import { Icon } from "@/components/Icon";

/**
 * Shown when a page throws while rendering, for example when the API answers with data the
 * page did not expect. The app shell stays usable and the page can be tried again.
 */
export default function Error({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  const digest = typeof error === "object" && error && "digest" in error ? String((error as { digest?: string }).digest || "") : "";

  return (
    <main className="main">
      <div className="content page-content">
        <div className="empty-state" role="alert" style={{ marginTop: 24 }}>
          <div className="empty-state-icon" style={{ color: "var(--danger)" }}>
            <Icon name="alert" size={20} />
          </div>
          <h1 className="empty-state-title">This page could not be shown</h1>
          <p className="empty-state-desc">
            Something went wrong while loading it. Your data was not changed. Try again, or go back to the overview.
          </p>
          <div style={{ display: "flex", gap: 8, marginTop: 16 }}>
            <button type="button" className="ds-btn ds-btn-primary ds-btn-md" onClick={() => retry()}>
              Try again
            </button>
            <Link href="/" className="ds-btn ds-btn-secondary ds-btn-md">
              Go to overview
            </Link>
          </div>
          {digest && <p className="text-xs text-faint" style={{ marginTop: 14 }}>Reference: {digest}</p>}
        </div>
      </div>
    </main>
  );
}
