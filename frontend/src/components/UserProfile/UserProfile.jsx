// components/UserProfile/UserProfile.jsx
import React, { useState, useRef, useEffect } from "react";
import {
  X, Camera, AtSign, FileText,
  Save, Check, Loader2, Mail,
} from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import "./userprofile.css";

// Use API_BASE from client.js which reads from VITE_API_URL env var
import { API_BASE, apiFetch } from "../../api/client";

function resolveUrl(url) {
  if (!url) return null;
  if (url.startsWith("http")) return url;
  // Construct API base dynamically
  return `${API_BASE}${url}`;
}

export default function UserProfile({ onClose }) {
  const { profile, saveProfile, saveAvatar } = useAuth();

  const [form, setForm] = useState({
    full_name: "",
    bio:       "",
  });

  const [saving,        setSaving]        = useState(false);
  const [saved,         setSaved]         = useState(false);
  const [avatarLoading, setAvatarLoading] = useState(false);
  const [previewUrl,    setPreviewUrl]    = useState(null);
  const [error,         setError]         = useState("");
  const [initialized,   setInitialized]   = useState(false);
  const fileRef = useRef(null);

  // The ONLY place we sync from context → local state.
  // Runs once when profile first becomes available (initialized=false),
  // and again whenever the email changes (different user logged in).
  const lastEmailRef = useRef(null);

  useEffect(() => {
    if (!profile) return;

    const emailChanged = lastEmailRef.current !== profile.email;
    const firstLoad    = !initialized;

    if (firstLoad || emailChanged) {
      lastEmailRef.current = profile.email;
      setForm({
        full_name: profile.full_name || "",
        bio:       profile.bio       || "",
      });
      setPreviewUrl(resolveUrl(profile.pfp_url));
      setSaved(false);
      setError("");
      setInitialized(true);
    }
  }, [profile?.email, profile?.full_name, profile?.bio, profile?.pfp_url, initialized]);
  //  ↑ We DO watch the fields here, but only apply them when email changes
  //    or on first load — guarded by the if-check above, so typing never resets.

  // Restore focus when modal closes
  useEffect(() => {
    const prev = document.activeElement;
    return () => prev?.focus();
  }, []);

  const handleChange = (e) =>
    setForm((f) => ({ ...f, [e.target.name]: e.target.value }));

  const handleAvatarChange = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (!file.type.startsWith("image/")) return setError("Please select an image file.");
    if (file.size > 2 * 1024 * 1024) return setError("Image must be under 2 MB.");
    setError("");

    const reader = new FileReader();
    reader.onload = (ev) => setPreviewUrl(ev.target.result);
    reader.readAsDataURL(file);

    setAvatarLoading(true);
    try {
      const result = await saveAvatar(file);
      if (result?.pfp_url) setPreviewUrl(resolveUrl(result.pfp_url));
    } catch (err) {
      setError(err.message || "Avatar upload failed");
    } finally {
      setAvatarLoading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const handleSave = async (e) => {
    e.preventDefault();
    setError("");
    setSaving(true);
    try {
      await saveProfile(form);
      setSaved(true);
      setTimeout(() => setSaved(false), 2500);
    } catch (err) {
      setError(err.message || "Failed to save profile");
    } finally {
      setSaving(false);
    }
  };

  const initials = form.full_name
    ? form.full_name.split(" ").map((w) => w[0]).join("").slice(0, 2).toUpperCase()
    : (profile?.email?.[0] || "U").toUpperCase();

  // Show a subtle loading state while profile hasn't arrived yet
  if (!initialized) {
    return (
      <div className="profile-overlay" onClick={(e) => e.target === e.currentTarget && onClose()}>
        <div className="profile-modal" role="dialog" aria-modal="true" aria-label="Edit profile">
          <div className="profile-header">
            <span className="profile-header-label">Profile</span>
            <button className="profile-close" onClick={onClose} aria-label="Close"><X size={18} /></button>
          </div>
          <div style={{ display: "flex", justifyContent: "center", padding: "48px 0" }}>
            <Loader2 size={24} className="spin" style={{ color: "rgba(255,255,255,0.4)" }} />
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="profile-overlay" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="profile-modal" role="dialog" aria-modal="true" aria-label="Edit profile">

        {/* ── Header ─────────────────────────────────────────────────────── */}
        <div className="profile-header">
          <span className="profile-header-label">Profile</span>
          <button className="profile-close" onClick={onClose} aria-label="Close">
            <X size={18} />
          </button>
        </div>

        {/* ── Avatar ─────────────────────────────────────────────────────── */}
        <div className="profile-avatar-section">
          <div className="profile-avatar-wrap">
            {previewUrl ? (
              <img
                src={previewUrl}
                alt="Profile"
                className="profile-avatar-img"
                onError={() => setPreviewUrl(null)}
              />
            ) : (
              <div className="profile-avatar-initials">{initials}</div>
            )}
            {avatarLoading && (
              <div className="profile-avatar-overlay">
                <Loader2 size={20} className="spin" />
              </div>
            )}
            <button
              className="profile-avatar-btn"
              onClick={() => fileRef.current?.click()}
              title="Change photo"
              type="button"
            >
              <Camera size={14} />
            </button>
          </div>
          <input
            ref={fileRef}
            type="file"
            accept="image/*"
            style={{ display: "none" }}
            onChange={handleAvatarChange}
          />
          <div className="profile-avatar-meta">
            <div className="profile-display-name">
              {form.full_name || "Your Username"}
            </div>
            <div className="profile-email-pill">
              <Mail size={11} />
              {profile?.email}
            </div>
          </div>
        </div>

        {/* ── Divider ────────────────────────────────────────────────────── */}
        <div className="profile-divider" />

        {/* ── Form ───────────────────────────────────────────────────────── */}
        <form className="profile-form" onSubmit={handleSave}>

          <div className="profile-field">
            <label className="profile-label">Username</label>
            <div className="profile-input-wrap">
              <AtSign size={15} />
              <input
                name="full_name"
                value={form.full_name}
                onChange={handleChange}
                placeholder="Your username"
                maxLength={100}
                autoComplete="username"
              />
            </div>
          </div>

          <div className="profile-field">
            <label className="profile-label">Bio</label>
            <div className="profile-input-wrap profile-textarea-wrap">
              <FileText size={15} style={{ marginTop: "3px", flexShrink: 0 }} />
              <textarea
                name="bio"
                value={form.bio}
                onChange={handleChange}
                placeholder="A short bio about yourself"
                maxLength={300}
                rows={3}
              />
            </div>
            <span className="profile-char-count">{form.bio.length}/300</span>
          </div>

          {error && <p className="profile-error">{error}</p>}

          <button
            type="submit"
            className={`profile-save-btn ${saved ? "saved" : ""}`}
            disabled={saving}
          >
            {saving ? (
              <><Loader2 size={15} className="spin" /> Saving…</>
            ) : saved ? (
              <><Check size={15} /> Saved</>
            ) : (
              <><Save size={15} /> Save Changes</>
            )}
          </button>
        </form>

      </div>
    </div>
  );
}