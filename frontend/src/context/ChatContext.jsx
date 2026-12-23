// context/ChatContext.jsx
import React, {
  createContext,
  useContext,
  useState,
  useRef,
  useCallback,
  useEffect,
} from "react";
import { sendMessage, getHistory, listConversations, deleteConversation, newRequestId, jobProgress } from "../api/tasks";
import { useAuth } from "./AuthContext";

const ChatContext = createContext(null);

export function ChatProvider({ children }) {
  const { user } = useAuth();

  const [messages, setMessages] = useState([]);
  const [conversationId, setConversationId] = useState(null);
  const [conversations, setConversations] = useState([]);
  const [conversationsLoading, setConversationsLoading] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [progress, setProgress] = useState(null);
  const [stopping, setStopping] = useState(false);
  const active = useRef(null);
  const view = useRef(0);
  const restored = useRef(null);
  const storageKey = user?.user_id ? 'eve.active.' + user.user_id : null;
  const remember = useCallback((id) => {
    if (!storageKey) return;
    try {
      if (id) sessionStorage.setItem(storageKey, id);
      else sessionStorage.removeItem(storageKey);
    } catch { /* Private browsing may disable tab storage. */ }
  }, [storageKey]);

  const [hasStartedChat, setHasStartedChat] = useState(false);
  const [deletingIds, setDeletingIds] = useState(new Set());

  // ── KEY FIX: reset ALL chat state whenever the user changes (login/logout) ──
  useEffect(() => {
    active.current = null;
    view.current++;
    setProgress(null);
    setStopping(false);
    setMessages([]);
    setConversationId(null);
    setHasStartedChat(false);
    setConversations([]);
    setDeletingIds(new Set());
    let saved = null;
    try { if (storageKey) saved = sessionStorage.getItem(storageKey); } catch { /* optional */ }
    active.current = saved;
    restored.current = saved ? view.current : null;
    setIsLoading(Boolean(saved));
  }, [storageKey]);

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
    const generation = ++view.current;
    try {
      const data = await getHistory(convId, 50);
      if (generation !== view.current) return;
      const loaded = (data.messages || []).map((m, i) => ({
        id: `hist-${convId}-${i}`,
        type: m.role === "user" ? "user" : "ai",
        content: m.content,
        files: m.files,
        file: m.file || null,
        timestamp: new Date(m.timestamp).toLocaleTimeString("en-US", {
          hour: "2-digit",
          minute: "2-digit",
        }),
      }));
      setMessages(loaded);
      setConversationId(convId);
      setHasStartedChat(loaded.length > 0);
    } catch (err) {
      console.error("Failed to load conversation:", err);
    }
  }, []);

  useEffect(() => {
    const id = active.current;
    if (!id) return;
    let disposed = false;
    let timer;
    async function poll() {
      try {
        const status = await jobProgress(id, stopping);
        if (disposed || active.current !== id) return;
        if (restored.current !== null && (!status || status.response != null)) {
          const sameView = restored.current === view.current;
          restored.current = null;
          active.current = null;
          remember(null);
          setProgress(null);
          setStopping(false);
          setIsLoading(false);
          if (status && sameView) loadConversation(status.conversation_id);
          refreshConversations();
          return;
        }
        if (status) {
          remember(id);
          setProgress(status);
          if (status.response != null) return;
        }
      } catch {
        if (disposed || active.current !== id) return;
        setProgress(prev => ({ ...prev, offline: true }));
      }
      timer = setTimeout(poll, 1000);
    }
    timer = setTimeout(poll, stopping ? 0 : 350);
    return () => {
      disposed = true;
      clearTimeout(timer);
    };
  }, [isLoading, stopping, remember, loadConversation, refreshConversations]);

  const send = useCallback(
    async (text, files = []) => {
      if ((!text.trim() && files.length === 0) || active.current || isLoading) return;
      const id = newRequestId();
      const generation = ++view.current;
      active.current = id;
      setProgress(null);
      setStopping(false);

      const userMsg = {
        id: `user-${Date.now()}`,
        type: "user",
        originalText: text,
        originalFiles: files,
        content: files.length
          ? `${text}\n\n📎 Files: ${files.map((f) => f.name).join(", ")}`
          : text,
        timestamp: new Date().toLocaleTimeString("en-US", {
          hour: "2-digit",
          minute: "2-digit",
        }),
      };

      setMessages((prev) => [...prev, userMsg]);
      setHasStartedChat(true);
      setIsLoading(true);

      try {
        const data = await sendMessage(text, conversationId, files, id);
        if (active.current !== id) return;
        if (generation !== view.current) {
          refreshConversations();
          return;
        }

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
          type: ["failed", "timed_out"].includes(data.execution_status) ? "error" : "ai",
          content: responseText,
          timestamp: new Date().toLocaleTimeString("en-US", {
            hour: "2-digit",
            minute: "2-digit",
          }),
          files: data.files,
          file: data.file || null,
        };

        setMessages((prev) => [...prev, aiMsg]);
        refreshConversations();
      } catch (err) {
        if (generation !== view.current || active.current !== id) return;
        setMessages((prev) => [
          ...prev,
          {
            id: `err-${Date.now()}`,
            type: "error",
            content: `❌ ${err.message}`,
            timestamp: new Date().toLocaleTimeString("en-US", {
              hour: "2-digit",
              minute: "2-digit",
            }),
          },
        ]);
      } finally {
        if (active.current === id) {
          active.current = null;
          remember(null);
          setProgress(null);
          setStopping(false);
          setIsLoading(false);
        }
      }
    },
    [conversationId, isLoading, refreshConversations, remember]
  );

  const retry = useCallback((specificMessage = null) => {
    if (isLoading || messages.length === 0) return;

    let textToResend;
    let filesToResend;

    if (specificMessage && specificMessage.type === "user") {
      textToResend = specificMessage.originalText !== undefined ? specificMessage.originalText : specificMessage.content;
      filesToResend = specificMessage.originalFiles || [];
      // Do not slice the history if retrying an older message, just append to bottom
      setTimeout(() => send(textToResend, filesToResend), 0);
      return;
    }

    // Default behavior: Find the last user message
    const lastUserMsgIndex = [...messages].reverse().findIndex(m => m.type === "user");
    if (lastUserMsgIndex === -1) return;

    const actualIndex = messages.length - 1 - lastUserMsgIndex;
    const lastUserMsg = messages[actualIndex];

    textToResend = lastUserMsg.originalText !== undefined ? lastUserMsg.originalText : lastUserMsg.content;
    filesToResend = lastUserMsg.originalFiles || [];

    // Remove the last user message and any subsequent errors/AI messages
    setMessages(prev => prev.slice(0, actualIndex));

    // Defer the send call so it picks up the state update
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
    view.current++;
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
        progress,
        stopping,
        cancelTask: () => setStopping(true),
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
