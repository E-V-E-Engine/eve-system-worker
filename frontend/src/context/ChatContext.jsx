// context/ChatContext.jsx
import React, {
  createContext,
  useContext,
  useState,
  useCallback,
  useEffect,
} from "react";
import { sendMessage, getHistory, listConversations, deleteConversation } from "../api/tasks";
import { useAuth } from "./AuthContext";

const ChatContext = createContext(null);

// ── Helper: format any date to HH:MM (24h) ──────────────────────────────────
function fmt24(date) {
  return new Date(date).toLocaleTimeString("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export function formatConversationDate(ts) {
  if (!ts) return "";
  const date = new Date(ts);
  const now = new Date();
  const diffMs = now - date;
  const diffDays = Math.floor(diffMs / (1000 * 60 * 60 * 24));

  if (diffDays === 0) return "Today";
  if (diffDays === 1) return "Yesterday";
  if (diffDays < 7) return `${diffDays} days ago`;
  return date.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

export function ChatProvider({ children }) {
  const { user } = useAuth();

  const [messages, setMessages] = useState([]);
  const [conversationId, setConversationId] = useState(null);
  const [conversations, setConversations] = useState([]);
  const [conversationsLoading, setConversationsLoading] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [hasStartedChat, setHasStartedChat] = useState(false);
  const [deletingIds, setDeletingIds] = useState(new Set());

  // Reset ALL chat state whenever the user changes (login/logout)
  useEffect(() => {
    setMessages([]);
    setConversationId(null);
    setHasStartedChat(false);
    setConversations([]);
    setDeletingIds(new Set());
    setIsLoading(false);
  }, [user]);

  const refreshConversations = useCallback(async () => {
    if (!user) { setConversations([]); return; }
    try {
      const data = await listConversations();
      setConversations(data.conversations || []);
    } catch (_) { }
  }, [user]);

  useEffect(() => {
    if (user) {
      setConversationsLoading(true);
      listConversations()
        .then((data) => setConversations(data.conversations || []))
        .catch(() => { })
        .finally(() => setConversationsLoading(false));
    } else {
      setConversations([]);
    }
  }, [user]);

  const loadConversation = useCallback(async (convId) => {
    try {
      const data = await getHistory(convId, 50);
      const loaded = (data.messages || []).map((m, i) => ({
        id: `hist-${convId}-${i}`,
        type: m.role === "user" ? "user" : "ai",
        content: m.content,
        // ✅ Use the server's actual timestamp, formatted as 24h
        timestamp: fmt24(m.timestamp),
      }));
      setMessages(loaded);
      setConversationId(convId);
      setHasStartedChat(loaded.length > 0);
    } catch (err) {
      console.error("Failed to load conversation:", err);
    }
  }, []);

  const send = useCallback(
    async (text, files = []) => {
      if ((!text.trim() && files.length === 0) || isLoading) return;

      const userMsg = {
        id: `user-${Date.now()}`,
        type: "user",
        originalText: text,
        originalFiles: files,
        content: files.length
          ? `${text}\n\n📎 Files: ${files.map((f) => f.name).join(", ")}`
          : text,
        // ✅ 24h format
        timestamp: fmt24(new Date()),
      };

      setMessages((prev) => [...prev, userMsg]);
      setHasStartedChat(true);
      setIsLoading(true);

      try {
        const data = await sendMessage(text, conversationId, files);

        const returnedId = data.conversation_id;
        if (returnedId && returnedId !== conversationId) {
          setConversationId(returnedId);
          refreshConversations();
        }

        let responseText = data.response || "";
        if (typeof responseText === "string") {
          responseText = responseText
            .replace(/\\n/g, "\n")
            .replace(/\\"/g, '"');
          if (responseText.includes("Heres the image:")) {
            responseText = responseText.replace("Heres the image:", "🎨 Generated image:");
          }
        }

        const aiMsg = {
          id: `ai-${Date.now()}`,
          type: "ai",
          content: responseText,
          // ✅ 24h format
          timestamp: fmt24(new Date()),
          file: data.file || null,
        };

        setMessages((prev) => [...prev, aiMsg]);
        refreshConversations();
      } catch (err) {
        setMessages((prev) => [
          ...prev,
          {
            id: `err-${Date.now()}`,
            type: "error",
            content: `❌ ${err.message}`,
            // ✅ 24h format
            timestamp: fmt24(new Date()),
          },
        ]);
      } finally {
        setIsLoading(false);
      }
    },
    [conversationId, isLoading, refreshConversations]
  );

  const retry = useCallback((specificMessage = null) => {
    if (isLoading || messages.length === 0) return;

    let textToResend;
    let filesToResend;

    if (specificMessage && specificMessage.type === "user") {
      textToResend = specificMessage.originalText !== undefined
        ? specificMessage.originalText
        : specificMessage.content;
      filesToResend = specificMessage.originalFiles || [];
      setTimeout(() => send(textToResend, filesToResend), 0);
      return;
    }

    const lastUserMsgIndex = [...messages].reverse().findIndex(m => m.type === "user");
    if (lastUserMsgIndex === -1) return;

    const actualIndex = messages.length - 1 - lastUserMsgIndex;
    const lastUserMsg = messages[actualIndex];

    textToResend = lastUserMsg.originalText !== undefined
      ? lastUserMsg.originalText
      : lastUserMsg.content;
    filesToResend = lastUserMsg.originalFiles || [];

    setMessages(prev => prev.slice(0, actualIndex));
    setTimeout(() => send(textToResend, filesToResend), 0);
  }, [isLoading, messages, send]);

  const removeConversation = useCallback(
    async (convId) => {
      setDeletingIds((prev) => new Set([...prev, convId]));

      try {
        await deleteConversation(convId);
      } catch (err) {
        setDeletingIds((prev) => {
          const next = new Set(prev);
          next.delete(convId);
          return next;
        });
        console.error("Failed to delete conversation:", err);
        return;
      }

      setTimeout(() => {
        setConversations((prev) =>
          prev.filter((c) => c.conversation_id !== convId)
        );
        setDeletingIds((prev) => {
          const next = new Set(prev);
          next.delete(convId);
          return next;
        });
        if (convId === conversationId) {
          setMessages([]);
          setConversationId(null);
          setHasStartedChat(false);
        }
      }, 350);
    },
    [conversationId]
  );

  const startNewConversation = useCallback(() => {
    setMessages([]);
    setConversationId(null);
    setHasStartedChat(false);
  }, []);

  return (
    <ChatContext.Provider
      value={{
        messages,
        conversationId,
        conversations,
        conversationsLoading,
        deletingIds,
        isLoading,
        hasStartedChat,
        send,
        retry,
        loadConversation,
        startNewConversation,
        removeConversation,
        refreshConversations,
      }}
    >
      {children}
    </ChatContext.Provider>
  );
}

export const useChat = () => useContext(ChatContext);