import { API_BASE } from "../../api/client";
// components/Navbar/Navbar.jsx
import "./navbar.css";
import React, { useState, useEffect, useRef } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { TextAlignJustify, X, LogOut, Settings, Power } from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import UserProfile from "../UserProfile/UserProfile";

export default function Navbar() {
  const [menuOpen, setMenuOpen] = useState(false);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();
  const active = location.pathname;
  const userMenuRef = useRef(null);

  const { user, profile, loading, signOut } = useAuth();

  useEffect(() => {
    const handler = (e) => {
      if (userMenuRef.current && !userMenuRef.current.contains(e.target))
        setUserMenuOpen(false);
    };
    if (userMenuOpen) document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [userMenuOpen]);

  useEffect(() => {
    setUserMenuOpen(false);
    setMenuOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (menuOpen && window.innerWidth <= 768)
      document.body.classList.add("menu-open");
    else document.body.classList.remove("menu-open");
    return () => document.body.classList.remove("menu-open");
  }, [menuOpen]);

  const handleLogout = async () => {
    try {
      await signOut();
      setUserMenuOpen(false);
      setMenuOpen(false);
      navigate("/home");
    } catch (err) {
      console.error("Logout failed:", err);
    }
  };

  const handleKillSwitch = async () => {
    const confirm = window.confirm("🚨 DANGER: Are you sure you want to instantly kill the entire backend system?");
    if (!confirm) return;

    try {
      const response = await fetch(`${API_BASE}/api/system/kill`, {
        method: "POST",
        credentials: "include",
      });
      if (response.ok) {
        alert("System shutdown command sent. Backend is now offline.");
      } else {
        alert("Failed to send shutdown command.");
      }
    } catch (err) {
      alert("Backend is offline or unreachable.");
    }
  };

  const openProfile = () => {
    setUserMenuOpen(false);
    setMenuOpen(false);
    setProfileOpen(true);
  };

  const toggleMenu = () => {
    setMenuOpen((p) => !p);
    setUserMenuOpen(false);
  };

  const AvatarBadge = ({ size = 28 }) => {
    const [imgError, setImgError] = useState(false);
    const resolveUrl = (url) => {
      if (!url) return null;
      if (url.startsWith("http")) return url;
      return `${API_BASE}${url}`;
    };

    if (profile?.pfp_url && !imgError) {
      return (
        <img
          src={resolveUrl(profile.pfp_url)}
          alt="avatar"
          className="nav-avatar-img"
          style={{
            width: size,
            height: size,
            borderRadius: 8,
            objectFit: "cover",
          }}
          onError={() => setImgError(true)}
        />
      );
    }
    const initials = profile?.full_name
      ? profile.full_name
        .split(" ")
        .map((w) => w[0])
        .join("")
        .slice(0, 2)
        .toUpperCase()
      : (user?.email?.[0] || "U").toUpperCase();
    return (
      <span
        className="nav-avatar-initials"
        style={{ width: size, height: size, fontSize: size * 0.38 }}
        aria-hidden="true"
      >
        {initials}
      </span>
    );
  };

  const displayName = profile?.full_name || user?.email || "";
  const shortName =
    displayName.length > 20 ? displayName.slice(0, 18) + "…" : displayName;

  const renderAuthSection = () => {
    if (loading) {
      return (
        <div
          className="nav-link-skeleton"
          style={{
            width: 100,
            height: 20,
            background: "rgba(255,255,255,0.1)",
            borderRadius: 4,
            opacity: 0.6,
          }}
        />
      );
    }

    if (!user) {
      return (
        <Link
          to="/login"
          className={`nav-link ${active === "/login" ? "active" : ""}`}
          onClick={() => setMenuOpen(false)}
        >
          Get Started
        </Link>
      );
    }

    return (
      <>
        <Link
          to="/dashboard"
          className={`nav-link ${active === "/dashboard" ? "active" : ""}`}
          onClick={() => setMenuOpen(false)}
        >
          Dashboard
        </Link>

        {user.email === "ignite.techteam33@gmail.com" && (
          <>
            <Link
              to="/master"
              className={`nav-link ${active === "/master" ? "active" : ""}`}
              onClick={() => setMenuOpen(false)}
            >
              Master
            </Link>

            <Link
              to="/agents"
              className={`nav-link ${active.includes("/agent") ? "active" : ""}`}
              onClick={() => setMenuOpen(false)}
              title="Agent Terminals"
            >
              Agents
            </Link>

            <button
              type="button"
              className="nav-link kill-switch-btn"
              onClick={handleKillSwitch}
              title="Kill Backend System"
            >
              <Power size={18} />
            </button>
          </>
        )}

        <div className="user-dropdown" ref={userMenuRef}>
          <button
            type="button"
            onClick={() => setUserMenuOpen((p) => !p)}
            aria-haspopup="true"
            aria-expanded={userMenuOpen}
          >
            <AvatarBadge size={26} />
            <span>{shortName}</span>
          </button>

          {userMenuOpen && (
            <div className="user-menu">
              <button
                type="button"
                onClick={openProfile}
                className="user-menu-profile"
              >
                <Settings size={15} />
                Edit Profile
              </button>
              <div className="user-menu-separator" />
              <button
                type="button"
                onClick={handleLogout}
                className="user-menu-logout"
              >
                <LogOut size={15} />
                Logout
              </button>
            </div>
          )}
        </div>
      </>
    );
  };

  return (
    <>
      <div id="navbar" className={menuOpen ? "expanded" : ""}>
        <div className="brand">
          <div className="brand-name">
            <h1>
              <Link to="/home">E.v.e</Link>
            </h1>
          </div>

          <div className={`brand-links ${menuOpen ? "open" : ""}`}>
            <Link
              to="/home"
              className={`nav-link ${active === "/home" ? "active" : ""}`}
              onClick={() => setMenuOpen(false)}
            >
              Home
            </Link>

            <Link
              to="/about"
              className={`nav-link ${active === "/about" ? "active" : ""}`}
              onClick={() => setMenuOpen(false)}
            >
              About
            </Link>

            {renderAuthSection()}
          </div>

          <button
            type="button"
            className="navbar-toggler"
            onClick={toggleMenu}
            aria-label="Toggle menu"
            aria-expanded={menuOpen}
          >
            {menuOpen ? <X /> : <TextAlignJustify />}
          </button>
        </div>
      </div>

      {profileOpen && <UserProfile onClose={() => setProfileOpen(false)} />}
    </>
  );
}
