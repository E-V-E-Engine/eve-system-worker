import { API_BASE } from "../api/client";
import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Code2, BookOpen, BarChart3, Terminal } from "lucide-react";


export default function AgentsHub() {
  const agents = [
    {
      id: "coding",
      name: "Coding Agent",
      description: "Code generation and debugging",
      icon: Code2,
      link: "/agent/coding",
      color: "from-[#ff1493] to-[#ff69b4]",
    },
    {
      id: "documentation",
      name: "Documentation Agent",
      description: "Documentation generation with PDF/DOCX support",
      icon: BookOpen,
      link: "/agent/documentation",
      color: "from-[#9d4edd] to-[#c77dff]",
    },
    {
      id: "analysis",
      name: "Analysis Agent",
      description: "Code analysis and deep analytical tasks",
      icon: BarChart3,
      link: "/agent/analysis",
      color: "from-[#00ffff] to-[#00e5ff]",
    },
    {
      id: "misc",
      name: "System / Misc",
      description: "Master controller, startup logs, and everything outside the three workers",
      icon: Terminal,
      link: "/agent/misc",
      color: "from-[#f97316] to-[#fb923c]",
    },
  ];

  // ── Live system stats ──────────────────────────────────────────────────────
  const [systemStats, setSystemStats] = useState({
    activeAgents: "—",
    systemStatus: "—",
    healthyWorkers: 0,
    totalWorkers: 0,
    loading: true,
    error: false,
  });

  useEffect(() => {
    const fetchStats = async () => {
      try {
        const res = await fetch(`${API_BASE}/api/logs/agents-metrics`, {
          credentials: "include",
        });
        if (!res.ok) throw new Error("non-200");
        const data = await res.json();

        const agents = data.agents || [];
        const healthy = agents.filter(
          (a) => (a.health || "healthy") === "healthy"
        ).length;
        const total = agents.length;

        // Derive status label
        const dead = agents.filter((a) => a.health === "dead").length;
        const degraded = agents.filter((a) => a.health === "degraded").length;
        let statusLabel = "HEALTHY";
        let statusColor = "text-green-400";
        if (dead > 0) {
          statusLabel = "FAILOVER";
          statusColor = "text-red-400";
        } else if (degraded > 0) {
          statusLabel = "DEGRADED";
          statusColor = "text-yellow-400";
        }

        setSystemStats({
          activeAgents: total > 0 ? String(healthy) : "0",
          systemStatus: statusLabel,
          statusColor,
          healthyWorkers: healthy,
          totalWorkers: total,
          loading: false,
          error: false,
        });
      } catch {
        setSystemStats((s) => ({ ...s, loading: false, error: true }));
      }
    };

    fetchStats();
    const interval = setInterval(fetchStats, 5000);
    return () => clearInterval(interval);
  }, []);
  // ──────────────────────────────────────────────────────────────────────────

  return (
    <div className="min-h-screen bg-[#0b1220] text-white pt-40 pb-20">
      <div className="max-w-[1200px] mx-auto px-6">
        {/* Header */}
        <div className="mb-12">
          <h1 className="text-4xl font-bold mb-2 text-transparent bg-clip-text bg-gradient-to-r from-cyan-400 to-blue-600">
            Agent Terminals
          </h1>
          <p className="text-slate-400">Select an agent to monitor and control</p>
        </div>

        {/* Agents Grid */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
          {agents.filter((a) => a.id !== "misc").map((agent) => {
            const IconComponent = agent.icon;
            return (
              <Link
                key={agent.id}
                to={agent.link}
                className="group relative overflow-hidden rounded-lg border border-white/10 bg-[#111a2d] hover:border-white/30 transition-all duration-300 hover:shadow-2xl hover:shadow-cyan-500/20"
              >
                <div
                  className={`absolute inset-0 bg-gradient-to-br ${agent.color} opacity-0 group-hover:opacity-10 transition-opacity duration-300`}
                />
                <div className="relative p-8 flex flex-col h-full">
                  <div
                    className={`inline-flex w-16 h-16 items-center justify-center rounded-lg mb-6 bg-gradient-to-br ${agent.color}`}
                  >
                    <IconComponent size={32} className="text-white" />
                  </div>
                  <h3 className="text-xl font-bold mb-2 group-hover:text-cyan-400 transition-colors">
                    {agent.name}
                  </h3>
                  <p className="text-slate-400 text-sm mb-6 flex-grow">
                    {agent.description}
                  </p>
                  <div className="flex items-center gap-2 text-xs font-mono">
                    <span className="inline-block w-2 h-2 rounded-full bg-green-400 animate-pulse" />
                    <span className="text-green-400">ONLINE</span>
                  </div>
                </div>
                <div
                  className={`absolute bottom-0 left-0 right-0 h-1 bg-gradient-to-r ${agent.color} transform -translate-x-full group-hover:translate-x-0 transition-transform duration-300`}
                />
              </Link>
            );
          })}
        </div>

        {/* System / Misc — separate utility row */}
        <div className="mt-6">
          <div className="text-xs text-slate-500 tracking-widest mb-3">
            [SYSTEM UTILITIES]
          </div>
          {agents.filter((a) => a.id === "misc").map((agent) => {
            const IconComponent = agent.icon;
            return (
              <Link
                key={agent.id}
                to={agent.link}
                className="group relative overflow-hidden rounded-lg border border-white/10 bg-[#0f1623] hover:border-orange-500/30 transition-all duration-300 flex items-center gap-6 px-8 py-5"
              >
                <div
                  className={`inline-flex w-12 h-12 items-center justify-center rounded-lg bg-gradient-to-br ${agent.color} flex-shrink-0`}
                >
                  <IconComponent size={24} className="text-white" />
                </div>
                <div className="flex-1">
                  <h3 className="text-base font-bold group-hover:text-orange-400 transition-colors">
                    {agent.name}
                  </h3>
                  <p className="text-slate-400 text-sm">{agent.description}</p>
                </div>
                <div className="flex items-center gap-2 text-xs font-mono">
                  <span className="inline-block w-2 h-2 rounded-full bg-orange-400" />
                  <span className="text-orange-400">SYSTEM</span>
                </div>
                <div
                  className={`absolute bottom-0 left-0 right-0 h-[2px] bg-gradient-to-r ${agent.color} transform -translate-x-full group-hover:translate-x-0 transition-transform duration-300`}
                />
              </Link>
            );
          })}
        </div>

        {/* Live Stats */}
        <div className="mt-12 grid grid-cols-1 md:grid-cols-3 gap-4">
          {/* Active Agents — live */}
          <div className="bg-[#111a2d] border border-white/10 rounded-lg p-6">
            <div className="text-sm text-slate-400 mb-2">[ACTIVE AGENTS]</div>
            <div className="text-3xl font-bold text-cyan-400">
              {systemStats.loading ? (
                <span className="text-slate-500 text-xl animate-pulse">...</span>
              ) : systemStats.error ? (
                <span className="text-slate-500 text-xl">N/A</span>
              ) : (
                systemStats.activeAgents
              )}
            </div>
            {!systemStats.loading && !systemStats.error && (
              <div className="text-xs text-slate-500 mt-1">
                {systemStats.healthyWorkers}/{systemStats.totalWorkers} healthy
              </div>
            )}
          </div>

          {/* System Status — live */}
          <div className="bg-[#111a2d] border border-white/10 rounded-lg p-6">
            <div className="text-sm text-slate-400 mb-2">[SYSTEM STATUS]</div>
            <div
              className={`text-3xl font-bold ${systemStats.loading || systemStats.error
                  ? "text-slate-500"
                  : systemStats.statusColor || "text-green-400"
                }`}
            >
              {systemStats.loading ? (
                <span className="text-xl animate-pulse">...</span>
              ) : systemStats.error ? (
                <span className="text-xl">OFFLINE</span>
              ) : (
                systemStats.systemStatus
              )}
            </div>
          </div>

          {/* Master Controller status */}
          <div className="bg-[#111a2d] border border-white/10 rounded-lg p-6">
            <div className="text-sm text-slate-400 mb-2">[MASTER]</div>
            <div className="text-3xl font-bold text-blue-400">
              {systemStats.loading ? (
                <span className="text-slate-500 text-xl animate-pulse">...</span>
              ) : systemStats.error ? (
                <span className="text-red-400 text-xl">DOWN</span>
              ) : (
                "ONLINE"
              )}
            </div>
            <div className="text-xs text-slate-500 mt-1">port 8001</div>
          </div>
        </div>
      </div>
    </div>
  );
}