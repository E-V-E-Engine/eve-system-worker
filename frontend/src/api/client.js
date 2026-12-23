// Vite development uses a separate API. A deployed build uses its own origin
// unless the operator supplies an explicit base URL at build time.
const configured = import.meta.env.VITE_API_URL?.trim();
export const API_BASE = (configured || (import.meta.env.DEV ? "http://localhost:8000" : ""))
  .replace(/\/+$/, "");

export async function apiFetch(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });

  if (!res.ok) {
    let message = "API error";
    try {
      const err = await res.json();
      message = err.detail || err.message || message;
    } catch (_) { }
    throw new Error(message);
  }

  // Handle empty responses (logout / 204)
  if (res.status === 204) return null;

  return res.json();
}