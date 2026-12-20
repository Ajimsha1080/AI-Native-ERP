/**
 * Centralized direct API client connecting Next.js frontend to FastAPI backend.
 * Zero 3rd party dependencies - direct REST communication with automatic token lifecycle.
 */

import { errorText } from "./api-error";
export type { ApiPath } from "./api-schema";
export { API_PATHS } from "./api-schema";

// In the browser the API is under the same address as the web app (see rewrites in next.config.ts)
const API_BASE = typeof window !== "undefined" ? "" : process.env.INTERNAL_API_URL || "http://127.0.0.1:8010";

export function getCsrfToken(): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie.match(/(?:^|;\s*)csrf_token=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : null;
}

class ApiClient {
  private base: string;

  constructor(baseUrl: string) {
    this.base = baseUrl ? baseUrl.replace(/\/$/, "") : "";
  }

  private async request(endpoint: string, options: RequestInit = {}): Promise<any> {
    const cleanEndpoint = endpoint.startsWith("/") ? endpoint : `/${endpoint}`;
    const url = endpoint.startsWith("http")
      ? endpoint
      : this.base
      ? `${this.base}${cleanEndpoint}`
      : cleanEndpoint;

    const headers = new Headers(options.headers || {});
    if (!headers.has("Content-Type") && !(options.body instanceof FormData)) {
      headers.set("Content-Type", "application/json");
    }

    const method = (options.method || "GET").toUpperCase();
    if (["POST", "PUT", "PATCH", "DELETE"].includes(method) && !headers.has("X-CSRF-Token")) {
      const csrf = getCsrfToken();
      if (csrf) {
        headers.set("X-CSRF-Token", csrf);
      }
    }

    const config: RequestInit = {
      credentials: "include",
      ...options,
      headers,
    };

    let response = await fetch(url, config);

    // If 401 Unauthorized, perform silent token refresh via HttpOnly cookie
    if (response.status === 401 && typeof window !== "undefined") {
      try {
        const csrf = getCsrfToken();
        const refreshRes = await fetch("/api/auth/refresh", {
          method: "POST",
          credentials: "include",
          headers: csrf ? { "X-CSRF-Token": csrf } : {},
        });
        if (refreshRes.ok) {
          const retryHeaders = new Headers(options.headers || {});
          if (!retryHeaders.has("Content-Type") && !(options.body instanceof FormData)) {
            retryHeaders.set("Content-Type", "application/json");
          }
          const newCsrf = getCsrfToken();
          if (["POST", "PUT", "PATCH", "DELETE"].includes(method) && newCsrf) {
            retryHeaders.set("X-CSRF-Token", newCsrf);
          }
          response = await fetch(url, { ...options, headers: retryHeaders, credentials: "include" });
        }
      } catch {}
    }

    if (!response.ok) {
      let errDetail = `HTTP ${response.status}`;
      try {
        const errData = await response.json();
        errDetail = errorText(errData, errData.message || errDetail);
      } catch {}
      throw new Error(errDetail);
    }

    return response.status === 204 ? null : response.json();
  }

  get(endpoint: string, options: RequestInit = {}) {
    return this.request(endpoint, { ...options, method: "GET" });
  }

  post(endpoint: string, body?: any, options: RequestInit = {}) {
    return this.request(endpoint, {
      ...options,
      method: "POST",
      body: body ? JSON.stringify(body) : undefined,
    });
  }

  put(endpoint: string, body?: any, options: RequestInit = {}) {
    return this.request(endpoint, {
      ...options,
      method: "PUT",
      body: body ? JSON.stringify(body) : undefined,
    });
  }

  patch(endpoint: string, body?: any, options: RequestInit = {}) {
    return this.request(endpoint, {
      ...options,
      method: "PATCH",
      body: body ? JSON.stringify(body) : undefined,
    });
  }

  /** Send a form with files. */
  upload(endpoint: string, form: FormData) {
    return this.request(endpoint, { method: "POST", body: form });
  }

  delete(endpoint: string, options: RequestInit = {}) {
    return this.request(endpoint, { ...options, method: "DELETE" });
  }
}

export const apiClient = new ApiClient(API_BASE);
export default apiClient;
