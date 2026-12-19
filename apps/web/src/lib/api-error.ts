/** Text of an API error. Validation errors arrive as a list. */
export function errorText(data: { detail?: unknown } | null, fallback: string): string {
  const detail = data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const text = detail.map((d: { msg?: string }) => d.msg?.replace(/^Value error, /, "")).filter(Boolean).join(" ");
    return text || fallback;
  }
  return fallback;
}
