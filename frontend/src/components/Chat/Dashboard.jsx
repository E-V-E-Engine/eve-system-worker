import { API_BASE } from "../../api/client";
import React from "react";
import { Link } from "react-router-dom";
import { useRef, useEffect, useState, useCallback, useMemo } from "react";
import { createPortal } from "react-dom";
import "./dashboard.css";
import {
  Send,
  Paperclip,
  X,
  Plus,
  Loader2,
  Sidebar,
  LogOut,
  Trash2,
  Copy,
  Check,
  MessageSquareHeart,
  Star,
  ChevronDown,
  RefreshCw,
  Download,
} from "lucide-react";
import { Button } from "../ui/Button";
import { ScrollArea } from "../ui/Scroll-area";
import {
  HandIcon,
  ImageIcon,
  CodeIcon,
  FileIcon,
  DownloadIcon,
} from "@radix-ui/react-icons";

import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "../ui/Sheet";

import { useAuth } from "../../context/AuthContext";
import { useChat } from "../../context/ChatContext";

const welcomeMessages = [
  "Ready to orchestrate intelligence?",
  "What task can I distribute for you today?",
  "Let's optimize your workflow together",
  "Your adaptive AI companion, at your service",
  "Seamless execution starts here",
  "Intelligence, distributed efficiently",
  "Master your tasks with precision",
  "Fault-tolerant intelligence awaits",
  "Let's build something remarkable",
  "Your orchestration engine is ready",
];

// Greetings used when we know the user's name
const namedGreetings = [
  (name) => `Welcome back, ${name}.`,
  (name) => `Good to see you again, ${name}.`,
  (name) => `Hey ${name}, ready to build something?`,
  (name) => `Hello, ${name}. What are we working on today?`,
  (name) => `${name}! Your orchestration engine is ready.`,
  (name) => `Great to have you back, ${name}.`,
  (name) => `What can I help you with today, ${name}?`,
];

// Greetings used when the profile has no name set
const anonymousGreetings = [
  "Welcome back! Ready to orchestrate intelligence?",
  "Good to see you. What task can I distribute today?",
  "Your adaptive AI companion is ready — what's the mission?",
  "Hey there. Let's build something remarkable.",
  "Intelligence, distributed efficiently. What shall we tackle?",
  "Seamless execution starts here. What do you need?",
];

const quickActions = [
  {
    label: (
      <div className="flex">
        <HandIcon className="qicons mr-2 mt-0.5" /> Say Hi
      </div>
    ),
    prompt: "Hi!",
  },
  {
    label: (
      <div className="flex">
        <ImageIcon className="qicons mr-2 mt-0.5" /> Generate Image
      </div>
    ),
    prompt: "Generate an image of a sunset over mountains",
  },
  {
    label: (
      <div className="flex">
        <CodeIcon className="qicons mr-2 mt-0.5" /> Write Code
      </div>
    ),
    prompt: "Write a Python function to calculate fibonacci numbers",
  },
  {
    label: (
      <div className="flex">
        <FileIcon className="qicons mr-2 mt-0.5" /> Documentation
      </div>
    ),
    prompt: "Write documentation for a REST API login endpoint",
  },
];

function CopyButton({ text, className = "" }) {
  const [copied, setCopied] = useState(false);
  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (_) { }
  };
  return (
    <button
      className={`copy-btn ${className}`}
      onClick={handleCopy}
      title="Copy"
    >
      {copied ? <Check size={13} /> : <Copy size={13} />}
    </button>
  );
}

function FeedbackModal({ onClose, messageContent, conversationId }) {
  const [rating, setRating] = useState(0);
  const [hovered, setHovered] = useState(0);
  const [message, setMessage] = useState("");
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState("");

  const handleSubmit = async () => {
    if (rating === 0) {
      setError("Please select a rating.");
      return;
    }
    setSending(true);
    setError("");
    try {
      const res = await fetch(`${API_BASE}/api/feedback/send`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          rating,
          message,
          conversation_id: conversationId || null,
          ai_message_snippet: messageContent
            ? messageContent.slice(0, 200)
            : null,
        }),
      });
      if (!res.ok) throw new Error("Failed");
      setSent(true);
      setTimeout(onClose, 2000);
    } catch (_) {
      setError("Failed to send. Please try again.");
    } finally {
      setSending(false);
    }
  };

  const labels = ["", "Poor", "Fair", "Good", "Great", "Excellent"];
  return (
    <div className="feedback-overlay" onClick={onClose}>
      <div className="feedback-modal" onClick={(e) => e.stopPropagation()}>
        <button className="feedback-close" onClick={onClose}>
          <X size={15} />
        </button>
        {sent ? (
          <div className="feedback-sent">
            <div className="feedback-sent-icon">
              <Check size={22} style={{ color: "#ff14a5" }} />
            </div>
            <p>Feedback received</p>
            <span>Thanks for helping us improve E.V.E.</span>
          </div>
        ) : (
          <>
            <p className="feedback-label">Response quality</p>
            <h3 className="feedback-title">How did we do?</h3>
            <p className="feedback-subtitle">Your feedback helps us improve.</p>
            <div className="feedback-stars">
              {[1, 2, 3, 4, 5].map((s) => (
                <button
                  key={s}
                  className={`feedback-star ${s <= (hovered || rating) ? "active" : ""}`}
                  onMouseEnter={() => setHovered(s)}
                  onMouseLeave={() => setHovered(0)}
                  onClick={() => setRating(s)}
                  title={labels[s]}
                >
                  <Star
                    size={28}
                    strokeWidth={1.5}
                    fill={s <= (hovered || rating) ? "#ff14a5" : "none"}
                    stroke={
                      s <= (hovered || rating)
                        ? "#ff14a5"
                        : "rgba(255,255,255,0.2)"
                    }
                  />
                </button>
              ))}
            </div>
            <textarea
              className="feedback-textarea"
              placeholder="Anything else to share? (optional)"
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              rows={3}
            />
            {error && <p className="feedback-error">{error}</p>}
            <button
              className="feedback-submit"
              onClick={handleSubmit}
              disabled={sending}
            >
              {sending ? (
                <Loader2 size={14} className="spin" />
              ) : (
                "Submit feedback"
              )}
            </button>
          </>
        )}
      </div>
    </div>
  );
}

function MarkdownContent({ content }) {
  const parts = [];
  let lastIndex = 0;
  const codeBlockRegex = /```([\w]*)\n?([\s\S]*?)```/g;
  let match;
  while ((match = codeBlockRegex.exec(content)) !== null) {
    if (match.index > lastIndex)
      parts.push({
        type: "text",
        content: content.slice(lastIndex, match.index),
      });
    parts.push({ type: "code", lang: match[1], content: match[2] });
    lastIndex = match.index + match[0].length;
  }
  if (lastIndex < content.length)
    parts.push({ type: "text", content: content.slice(lastIndex) });

  const renderText = (text) => {
    const html = text
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/^#### (.+)$/gm, "<b>$1</b>")
      .replace(/^### (.+)$/gm, "<h3>$1</h3>")
      .replace(/^## (.+)$/gm, "<h2>$1</h2>")
      .replace(/^# (.+)$/gm, "<h1>$1</h1>")
      .replace(/\n/g, "<br/>");
    return (
      <div
        className="message-markdown"
        dangerouslySetInnerHTML={{ __html: html }}
      />
    );
  };

  if (parts.length === 0) return renderText(content);
  return (
    <div>
      {parts.map((part, i) =>
        part.type === "code" ? (
          <div key={i} className="code-block-wrapper">
            <div className="code-block-header">
              <span className="code-lang">{part.lang || "code"}</span>
              <CopyButton text={part.content} />
            </div>
            <pre>
              <code>{part.content}</code>
            </pre>
          </div>
        ) : (
          <div key={i}>{renderText(part.content)}</div>
        ),
      )}
    </div>
  );
}

function downloadFile(fileData) {
  try {
    const byteCharacters = atob(fileData.content);
    const bytes = new Uint8Array(byteCharacters.length);
    for (let i = 0; i < byteCharacters.length; i++)
      bytes[i] = byteCharacters.charCodeAt(i);
    const blob = new Blob([bytes], { type: fileData.mime_type });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fileData.filename;
    document.body.appendChild(a);
    a.click();
    URL.revokeObjectURL(url);
    document.body.removeChild(a);
  } catch (e) {
    console.error("Download failed", e);
  }
}

function resolveAvatarUrl(url) {
  if (!url) return null;
  if (url.startsWith("http")) return url;
  return `${API_BASE}${url}`;
}

function MessageBubble({ message, conversationId, userAvatarUrl, onRetry }) {
  const isUser = message.type === "user";
  const isError = message.type === "error";
  const content = message.content ?? "";
  const [feedbackOpen, setFeedbackOpen] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);

  // Detect actual image responses — only:
  // 1. Markdown image syntax  ![alt](url)
  // 2. Pollinations.ai URL that is the primary/only content (not buried in text)
  // 3. data:image base64 URIs
  // This avoids treating text reports that mention https:// links as image messages.
  const urlMatch =
    content.match(/!\[.*?\]\((data:image\/[^)]+)\)/) ||
    content.match(/!\[.*?\]\((https?:\/\/[^\s)]+)\)/) ||
    (content.includes("pollinations.ai") &&
      // Only match if the URL appears within the first 200 chars (i.e. it IS the response, not a citation)
      content.slice(0, 200).match(/(https?:\/\/[^\s]+pollinations[^\s]*)/));
  const imageUrl = urlMatch ? (urlMatch[1] ?? urlMatch[0]) : null;

  return (
    <>
      <div
        className={`message ${isUser ? "user-message" : isError ? "error-message" : "ai-message"}`}
      >
        <div className="message-content">
          {!isUser && (
            <div className="message-avatar ai-avatar">
              <img src="/eve.jpeg" alt="EVE" className="avatar-eve" />
            </div>
          )}
          <div className="message-bubble-wrapper">
            <div className={`message-bubble ${imageUrl ? 'message-bubble--image-only' : ''}`}>
              {/* Display Image if generated */}
              {!isUser && imageUrl && (
                <div style={{ marginBottom: message.file ? "12px" : "0" }}>
                  <p className="image-label">Generated image:</p>
                  <img
                    src={imageUrl}
                    alt="Generated"
                    className="generated-image"
                    onClick={() => setIsFullscreen(true)}
                    role="button"
                    tabIndex={0}
                    onError={(e) => {
                      e.target.style.display = "none";
                    }}
                  />
                </div>
              )}

              {/* Display File Generation Text if present — hide ALL markdown when file attached */}
              {!isUser && message.file ? (
                <div style={{ padding: "8px 0" }}>
                  <strong style={{ display: "block", marginBottom: "4px" }}>📄 Document Ready!</strong>
                  <span style={{ color: "var(--text-muted, #888)", fontSize: "0.9em" }}>
                    Your document has been generated. Click the card below to download.
                  </span>
                </div>
              ) : isUser ? (
                <p style={{ whiteSpace: "pre-wrap", margin: 0 }}>{content}</p>
              ) : !imageUrl ? (
                <MarkdownContent content={content} />
              ) : null}
              {(message.files || (message.file ? [message.file] : [])).map((attachment, index) => (
                <div
                  key={index}
                  className="file-attachment-card"
                  onClick={() => downloadFile(attachment)}
                  onKeyDown={e => { if (e.key === "Enter") downloadFile(attachment); }}
                  role="button"
                  tabIndex={0}
                >
                  <div className="file-attachment-icon">
                    <FileIcon style={{ width: 22, height: 22 }} />
                  </div>
                  <div className="file-attachment-info">
                    <span className="file-attachment-name">{attachment.filename}</span>
                    <span className="file-attachment-sub">Click to download document</span>
                  </div>
                  <div className="file-attachment-action">
                    <DownloadIcon style={{ width: 18, height: 18 }} />
                  </div>
                </div>
              ))}
              <span className="message-time">{message.timestamp}</span>
            </div>
            <div
              className={`message-actions ${isUser ? "message-actions--user" : "message-actions--ai"}`}
            >
              <CopyButton text={content} />
              {isUser && onRetry && (
                <button
                  className="retry-trigger-btn"
                  onClick={() => onRetry(message)}
                  title="Retry this prompt"
                >
                  <RefreshCw size={13} />
                </button>
              )}
              {!isUser && !isError && (
                <button
                  className="feedback-trigger-btn"
                  onClick={() => setFeedbackOpen(true)}
                  title="Give feedback"
                >
                  <MessageSquareHeart size={13} />
                </button>
              )}
              {isError && onRetry && (
                <button
                  className="retry-trigger-btn"
                  onClick={() => onRetry()}
                  title="Retry request"
                >
                  <RefreshCw size={13} />
                </button>
              )}
            </div>
          </div>
          {isUser && (
            <div className="message-avatar user-avatar">
              {userAvatarUrl ? (
                <img
                  src={userAvatarUrl}
                  alt="You"
                  style={{
                    width: "100%",
                    height: "100%",
                    objectFit: "cover",
                    borderRadius: "inherit",
                  }}
                  onError={(e) => {
                    e.target.style.display = "none";
                  }}
                />
              ) : (
                <span className="avatar-text">You</span>
              )}
            </div>
          )}
        </div>
      </div>
      {feedbackOpen && (
        <FeedbackModal
          onClose={() => setFeedbackOpen(false)}
          messageContent={content}
          conversationId={conversationId}
        />
      )}
      {isFullscreen && imageUrl && createPortal(
        <div className="image-modal-overlay" onClick={() => setIsFullscreen(false)}>
          <button
            className="image-modal-download"
            onClick={(e) => {
              e.stopPropagation();
              const a = document.createElement('a');
              a.href = imageUrl;
              a.download = `EVE_Generated_Image_${Date.now()}.png`;
              document.body.appendChild(a);
              a.click();
              document.body.removeChild(a);
            }}
            title="Download Image"
          >
            <Download size={20} color="white" />
          </button>
          <button className="image-modal-close" onClick={() => setIsFullscreen(false)} title="Close">
            <X size={24} color="white" />
          </button>
          <img src={imageUrl} alt="Enlarged generated" className="image-modal-content" onClick={(e) => e.stopPropagation()} />
        </div>,
        document.body
      )}
    </>
  );
}

// ─────────────── Dashboard ──────────────────────
export default function Dashboard() {
  const { user, signOut, profile } = useAuth();
  const {
    messages,
    isLoading,
    progress,
    stopping,
    cancelTask,
    hasStartedChat,
    conversations,
    conversationId,
    conversationsLoading,
    deletingIds,
    send,
    retry,
    loadConversation,
    startNewConversation,
    removeConversation,
  } = useChat();

  const [inputValue, setInputValue] = useState("");
  const [uploadedFiles, setUploadedFiles] = useState([]);

  const greetingIdxRef = useRef(
    Math.floor(Math.random() * namedGreetings.length),
  );
  const anonIdxRef = useRef(
    Math.floor(Math.random() * anonymousGreetings.length),
  );

  const welcomeGreeting = useMemo(() => {
    const name = profile?.full_name?.trim();
    if (name) return namedGreetings[greetingIdxRef.current](name);
    return anonymousGreetings[anonIdxRef.current];
  }, [profile?.full_name]);

  const [currentWelcome] = useState(
    () => welcomeMessages[Math.floor(Math.random() * welcomeMessages.length)],
  );
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [convLoading, setConvLoading] = useState(false);
  const [showScrollBtn, setShowScrollBtn] = useState(false);

  const textareaRef = useRef(null);
  const fileInputRef = useRef(null);
  const messagesEndRef = useRef(null);
  const scrollRef = useRef(null);
  const userJustSentRef = useRef(false);

  const userAvatarUrl = resolveAvatarUrl(profile?.pfp_url);


  useEffect(() => {
    document.body.classList.add("dashboard-active");
    return () => document.body.classList.remove("dashboard-active");
  }, []);

  // Auto-resize textarea
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = el.scrollHeight + "px";
  }, [inputValue]);

  // Scroll to bottom helper
  const scrollToBottom = useCallback(() => {
    const el = scrollRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, []);

  // Show/hide the scroll-to-bottom button based on scroll position
  useEffect(() => {
    if (!hasStartedChat) {
      setShowScrollBtn(false);
      return;
    }

    const el = scrollRef.current;
    if (!el) return;

    const check = () => {
      const dist = el.scrollHeight - el.scrollTop - el.clientHeight;
      setShowScrollBtn(dist > 120);
    };

    check();
    el.addEventListener("scroll", check, { passive: true });
    return () => el.removeEventListener("scroll", check);
  }, [hasStartedChat]);

  useEffect(() => {
    if (!hasStartedChat) return;
    const el = scrollRef.current;
    if (!el) return;

    if (userJustSentRef.current) {
      el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
      userJustSentRef.current = false;
    } else {
      const dist = el.scrollHeight - el.scrollTop - el.clientHeight;
      if (dist < 200) {
        el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
      }
    }
  }, [messages, isLoading, hasStartedChat]);

  const handleFileChange = (e) => {
    console.log("File change triggered with files:", e.target.files);
    setUploadedFiles((prev) => [...prev, ...Array.from(e.target.files)]);
    e.target.value = "";
  };
  const removeFile = (idx) =>
    setUploadedFiles((prev) => prev.filter((_, i) => i !== idx));

  const handleSend = (e) => {
    e?.preventDefault();
    const text = inputValue.trim();
    if ((!text && uploadedFiles.length === 0) || isLoading) return;
    const files = [...uploadedFiles];
    setInputValue("");
    setUploadedFiles([]);
    userJustSentRef.current = true;
    send(text, files);
  };

  const handleKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend(e);
    }
  };

  const handleLoadConversation = useCallback(
    async (convId) => {
      setConvLoading(true);
      setUploadedFiles([]);          // clear any stale file chips
      if (fileInputRef.current) fileInputRef.current.value = ""; // clear underlying input state
      try {
        await loadConversation(convId);
      } finally {
        setConvLoading(false);
      }
      setSidebarOpen(false);
    },
    [loadConversation],
  );

  const handleDelete = useCallback(
    async (e, convId) => {
      e.stopPropagation();
      await removeConversation(convId);
    },
    [removeConversation],
  );

  return (
    <div className="dashboard-container">
      {/* ── Sidebar ── */}
      <div className="dashboard-header">
        <Sheet open={sidebarOpen} onOpenChange={setSidebarOpen}>
          <SheetTrigger asChild>
            <Button variant="ghost" size="icon" className="hamburger-btn">
              <Sidebar />
            </Button>
          </SheetTrigger>
          <SheetContent side="left" className="chat-history-sidebar">
            <SheetHeader>
              <SheetTitle className="history-title">Chat History</SheetTitle>
            </SheetHeader>
            {user && (
              <div className="sidebar-user">
                <span className="sidebar-user-email">{user.email}</span>
                <button
                  className="sidebar-signout flex justify-between"
                  onClick={signOut}
                >
                  <LogOut className="w-4 h-3 mt-0.5 mr-1.5" /> Log out
                </button>
              </div>
            )}
            <button
              className="new-chat-btn"
              onClick={() => {
                startNewConversation();
                setSidebarOpen(false);
              }}
            >
              <Plus size={16} /> New conversation
            </button>
            <ScrollArea className="history-scroll">
              <div className="history-list">
                {conversationsLoading ? (
                  <div className="history-loading">
                    <span className="loading-dot" />
                    <span className="loading-dot" />
                    <span className="loading-dot" />
                  </div>
                ) : conversations.length === 0 ? (
                  <p className="history-empty">No conversations yet.</p>
                ) : (
                  conversations.map((conv) => (
                    <div
                      key={conv.conversation_id}
                      className={[
                        "history-item",
                        conv.conversation_id === conversationId
                          ? "history-item--active"
                          : "",
                        deletingIds.has(conv.conversation_id)
                          ? "history-item--deleting"
                          : "",
                      ]
                        .filter(Boolean)
                        .join(" ")}
                      onClick={() =>
                        !deletingIds.has(conv.conversation_id) &&
                        handleLoadConversation(conv.conversation_id)
                      }
                    >
                      <div className="history-item-top">
                        <div className="history-item-title">
                          {conv.preview
                            ? conv.preview.slice(0, 48) +
                            (conv.preview.length > 48 ? "…" : "")
                            : "New conversation"}
                        </div>
                        <button
                          className="history-delete-btn"
                          onClick={(e) => handleDelete(e, conv.conversation_id)}
                          disabled={deletingIds.has(conv.conversation_id)}
                        >
                          {deletingIds.has(conv.conversation_id) ? (
                            <Loader2 size={13} className="spin" />
                          ) : (
                            <Trash2 size={13} />
                          )}
                        </button>
                      </div>
                      <div className="history-item-meta">
                        <span>
                          {new Date(conv.last_updated).toLocaleDateString(
                            "en-US",
                            { month: "short", day: "numeric" },
                          )}
                        </span>
                        <span className="history-item-count">
                          {conv.message_count} messages
                        </span>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </ScrollArea>
          </SheetContent>
        </Sheet>
      </div>

      {/* ── Chat area ── */}
      <div className="chat-content">
        {convLoading ? (
          <div className="conv-loading-screen">
            <div className="conv-loading-dots">
              <span className="loading-dot" />
              <span className="loading-dot" />
              <span className="loading-dot" />
            </div>
            <p className="conv-loading-text">Loading conversation…</p>
          </div>
        ) : !hasStartedChat ? (
          <div className="welcome-screen">
            <h1 className="welcome-text">{welcomeGreeting}</h1>
            <p className="welcome-subtitle">{currentWelcome}</p>
            <div className="video-container">
              <video
                className="agent-video"
                autoPlay
                loop
                muted
                playsInline
                src="/agent.mp4"
              />
            </div>
            <div className="quick-actions">
              {quickActions.map((qa, idx) => (
                <button
                  key={idx}
                  className="quick-action-chip"
                  onClick={() => {
                    setInputValue(qa.prompt);
                    textareaRef.current?.focus();
                  }}
                >
                  {qa.label}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div ref={scrollRef} className="messages-container">
            <div className="messages-inner">
              {messages.map((msg) => (
                <MessageBubble
                  key={msg.id}
                  message={msg}
                  conversationId={conversationId}
                  userAvatarUrl={userAvatarUrl}
                  onRetry={retry}
                />
              ))}
              <div ref={messagesEndRef} />
            </div>
          </div>
        )}
      </div>

      {/* ── Scroll-to-bottom button ── */}
      {hasStartedChat && showScrollBtn && (
        <button
          className="scroll-to-bottom-btn"
          onClick={scrollToBottom}
          title="Scroll to bottom"
        >
          <ChevronDown size={18} />
        </button>
      )}

      {/* ── File preview strip ── */}
      {uploadedFiles.length > 0 && (
        <div className="file-preview-strip">
          {uploadedFiles.map((file, idx) => (
            <div key={idx} className="file-chip">
              <span className="flex">
                <FileIcon className="mt-0.5 mr-1.5" /> {file.name} (
                {(file.size / 1024).toFixed(1)} KB)
              </span>
              <button
                className="file-chip-remove"
                onClick={() => removeFile(idx)}
              >
                <X size={12} />
              </button>
            </div>
          ))}
        </div>
      )}

      {/* ── Input bar (fixed at bottom) ── */}
      <div className="input-area">
        {isLoading && (
          <section className="task-progress" aria-label="Task progress">
            <div className="task-summary">
              <Loader2 size={16} className="spin thinking-spinner" />
              <strong role="status">
                {progress?.offline ? (stopping ? "Retrying cancellation…" : "Reconnecting…")
                  : stopping ? "Stopping task…"
                  : !progress ? "Preparing your request…"
                  : progress.execution_status === "queued" ? "Queued"
                  : progress.steps?.length ? "Task progress" : "Finishing…"}
              </strong>
              <button type="button" className="task-stop" disabled={stopping} onClick={cancelTask}>
                <span aria-hidden="true" /> Stop
              </button>
            </div>
            {progress?.steps?.map(step => (
              <div className="task-step" key={step.id}>
                <span>{step.capability.replaceAll("_", " ")}</span>
                <span>{step.worker || (step.status === "queued" ? "Waiting for worker" : "—")}</span>
                <span data-state={step.status}>{step.status}</span>
              </div>
            ))}
          </section>
        )}
        <form onSubmit={handleSend} className="input-form">
          <input
            id={`file-upload-${conversationId || "new"}`}
            ref={fileInputRef}
            type="file"
            multiple
            style={{ display: "none" }}
            onChange={handleFileChange}
          />
          <label htmlFor={`file-upload-${conversationId || "new"}`} className="attach-btn" style={{ cursor: 'pointer' }}>
            <Paperclip size={18} />
          </label>
          <textarea
            ref={textareaRef}
            rows={1}
            placeholder="Message E.V.E…"
            value={inputValue}
            onChange={(e) => setInputValue(e.target.value)}
            onKeyDown={handleKeyDown}
            className="chat-input"
            data-testid="chat-input"
            disabled={isLoading}
          />
          <button
            type="submit"
            className="send-button"
            disabled={
              isLoading || (!inputValue.trim() && uploadedFiles.length === 0)
            }
          >
            {isLoading ? (
              <Loader2 size={18} className="spin" />
            ) : (
              <Send size={18} />
            )}
          </button>
        </form>
      </div>
    </div>
  );
}
