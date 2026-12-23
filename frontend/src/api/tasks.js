// api/tasks.js
// All requests go to the FastAPI backend (port 8000),
// which then proxies to the master controller (port 8001).

import { API_BASE, apiFetch } from "./client";


async function apiFetchForm(path, formData) {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    credentials: "include",
    body: formData,
  });

  if (!res.ok) {
    let message = "API error";
    try {
      const err = await res.json();
      message = err.detail || err.message || message;
    } catch (_) { }
    throw new Error(message);
  }

  return res.json();
}

/**
 * Send a message through the backend proxy → master controller.
 * @param {string}      message        User's text
 * @param {string|null} conversationId Existing conversation ID (null = new)
 * @param {File[]}      files          Optional attachments
 */
export function newRequestId() {
  // randomUUID is unavailable on plain HTTP LAN origins.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
  return hex.replace(/(.{8})(.{4})(.{4})(.{4})(.{12})/, "$1-$2-$3-$4-$5");
}

export async function jobProgress(id, cancel = false) {
  const res = await fetch(`${API_BASE}/api/tasks/jobs/${id}${cancel ? "/cancel" : ""}`, {
    method: cancel ? "POST" : "GET",
    credentials: "include",
    cache: "no-store",
    signal: AbortSignal.timeout(6000),
  });
  if (res.status === 404) return null; // The master is still preparing the plan.
  if (!res.ok) throw new Error("Task status unavailable");
  return res.json();
}

export async function sendMessage(message, conversationId = null, files = [], requestId = newRequestId()) {
  const form = new FormData();
  form.append("request_id", requestId);
  form.append("message", message);
  if (conversationId) form.append("conversation_id", conversationId);
  files.forEach((f) => form.append("files", f));

  return apiFetchForm("/api/tasks/message", form);
}

/**
 * Fetch message history for a conversation (from DB — persists across sessions).
 * @param {string} conversationId
 * @param {number} limit
 */
export const getHistory = (conversationId, limit = 50) =>
  apiFetch(`/api/tasks/history/${conversationId}?limit=${limit}`);

/**
 * List all conversations for the sidebar (persists across sessions).
 */
export const listConversations = () => apiFetch("/api/tasks/conversations");

/**
 * Soft-delete a conversation.
 * @param {string} conversationId
 */
export const deleteConversation = (conversationId) =>
  apiFetch(`/api/tasks/conversations/${conversationId}`, { method: "DELETE" });
