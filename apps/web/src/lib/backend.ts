import type { NextRequest } from "next/server";

export { errorText } from "./api-error";

/** Address of the API as seen from this server. Never send it to the browser. */
export const API_BASE = (process.env.INTERNAL_API_URL || "http://127.0.0.1:8010").replace(/\/$/, "");

/**
 * Headers for a request to the API on behalf of a visitor. The API limits login attempts per
 * address; without the forwarded one, all visitors would share the address of this server.
 */
export function backendHeaders(req: NextRequest, extra: Record<string, string> = {}): Record<string, string> {
  const forwarded = req.headers.get("x-forwarded-for");
  return {
    "Content-Type": "application/json",
    ...(forwarded ? { "X-Forwarded-For": forwarded } : {}),
    ...extra,
  };
}
