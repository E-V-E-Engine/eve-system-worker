// api/client.js
//
// FIXED: API_BASE is read from the VITE_API_URL environment variable so the
// frontend works in production without a code change.
//
// Add to your frontend .env (development):
//   VITE_API_URL=http://localhost:8000
//
// Add to your production .env / hosting dashboard:
//   VITE_API_URL=https://your-production-api.com
//
// Falls back to http://parvathy.local:8000 so nothing breaks if the env var is missing.

console.log("API_BASE is:", import.meta.env.VITE_API_URL);
export const API_BASE = import.meta.env.VITE_API_URL || "http://parvathy.local:8000";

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