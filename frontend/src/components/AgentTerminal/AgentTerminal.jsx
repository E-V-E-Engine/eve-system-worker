import { API_BASE } from "../../api/client";
﻿import React, { useEffect, useRef, useState, useCallback, useMemo } from "react";
import {
  Activity,
  Wifi,
  AlertTriangle,
  RotateCcw,
  Cpu,
  CheckCircle2,
  Loader2,
  ArrowDownToLine,
} from "lucide-react";

// helpers
const getLineColor = (line) => {
  const l = line.toLowerCase();
  // Heartbeat lines — always pink regardless of worker prefix
  if (l.includes("heartbeat") || l.includes("💓") || l.includes("❤"))
    return "text-pink-400";
  if (l.includes("error") || l.includes("failed") || l.includes("exception"))
    return "text-red-400";
  if (l.includes("warning") || l.includes("warn"))
    return "text-yellow-400";
  if (
    l.includes("success") || l.includes("✅") ||
    l.includes("registered") || l.includes("ready") || l.includes("complete")
  )
    return "text-green-400";
  if (l.startsWith("[master]"))
    return "text-purple-400";
  if (l.startsWith("[coding]"))
    return "text-cyan-400";
  if (l.startsWith("[documentation]") || l.startsWith("[doc]"))
    return "text-blue-300";
  if (l.startsWith("[analysis]"))
    return "text-teal-400";
  if (l.includes("info") || l.includes("🚀") || l.includes("📡"))
    return "text-blue-300";
  return "text-slate-300";
};

const statusColor = (status) => {
  if (!status) return "text-slate-500";
  const s = status.toLowerCase();
  if (s === "healthy" || s === "active") return "text-green-400";
  if (s === "degraded" || s === "busy") return "text-yellow-400";
  if (s === "dead" || s === "offline") return "text-red-400";
  return "text-slate-400";
};

const statusDot = (status) => {
  if (!status) return "bg-slate-600";
  const s = status.toLowerCase();
  if (s === "healthy" || s === "active") return "bg-green-400 animate-pulse";
  if (s === "degraded" || s === "busy") return "bg-yellow-400 animate-pulse";
  if (s === "dead" || s === "offline") return "bg-red-500";
  return "bg-slate-500";
};

// Extract active task rows from queue.agents + capability_queues in workerStatus
const buildActiveTasks = (queue, dbAgents) => {
  if (!queue || !queue.agents) return [];
  const tasks = [];
  const agents = queue.agents || {};
  const capQueues = queue.capability_queues || {};

  Object.entries(agents).forEach(([agentId, info]) => {
    if (info.status === "busy" || info.current_task) {
      // Try to find a friendly name from db_agents
      const dbMatch = dbAgents?.find(
        (a) =>
          (a.name || "").toLowerCase() === agentId.toLowerCase() ||
          (a.specialization || "").toLowerCase() === (info.capabilities?.[0] || "").toLowerCase()
      );
      const cap = info.capabilities?.[0] || "unknown";
      const capStats = capQueues[cap] || {};
      tasks.push({
        agentId,
        name: dbMatch?.name || agentId,
        capability: cap,
        currentTask: info.current_task || null,
        status: info.status,
        waiting: capStats.waiting || 0,
        enqueued: capStats.enqueued || 0,
      });
    }
  });

  // Also show idle agents with waiting tasks
  Object.entries(agents).forEach(([agentId, info]) => {
    if (info.status !== "busy" && !info.current_task) {
      const cap = info.capabilities?.[0] || "unknown";
      const capStats = capQueues[cap] || {};
      if (capStats.waiting > 0) {
        const dbMatch = dbAgents?.find(
          (a) =>
            (a.name || "").toLowerCase() === agentId.toLowerCase() ||
            (a.specialization || "").toLowerCase() === cap.toLowerCase()
        );
        tasks.push({
          agentId,
          name: dbMatch?.name || agentId,
          capability: cap,
          currentTask: null,
          status: info.status,
          waiting: capStats.waiting || 0,
          enqueued: capStats.enqueued || 0,
        });
      }
    }
  });

  return tasks;
};

const AgentTerminal = ({ agentName, nodeId, showTaskExecution = true }) => {
  const [logs, setLogs] = useState([]);
  const [heartbeat, setHeartbeat] = useState({ cpu: 0, ram: 0, timestamp: null });
  const [workerStatus, setWorkerStatus] = useState({ workers: [], db_agents: [], queue: {}, reachable: false });
  const [fetchInfo, setFetchInfo] = useState({ count: 0, last: null, logCount: 0, source: "SSE" });
  const [isLoading, setIsLoading] = useState(false);
  const [activeTasks, setActiveTasks] = useState([]);
  const [autoScroll, setAutoScroll] = useState(true);
  const [sseStatus, setSseStatus] = useState("connecting"); // connecting | connected | error
  const [sseKey, setSseKey] = useState(0); // increment to force SSE reconnect

  const terminalRef = useRef(null);

  const parseHeartbeat = useCallback((lines) => {
    for (let i = lines.length - 1; i >= 0; i--) {
      const line = lines[i];
      if (line.includes("Heartbeat") || line.includes("heartbeat")) {
        const cpu = line.match(/CPU:\s*([\d.]+)%/);
        const ram = line.match(/RAM:\s*([\d.]+)%/);
        if (cpu || ram) {
          setHeartbeat({
            cpu: cpu ? parseFloat(cpu[1]) : 0,
            ram: ram ? parseFloat(ram[1]) : 0,
            timestamp: new Date().toLocaleTimeString(),
          });
          break;
        }
      }
    }
  }, []);

  // Derive the log prefix tag for this agent from the agentName prop
  // e.g. "E.V.E. CODING NODE" → "coding"  →  SSE param agent=coding
  const agentTag = useMemo(() => {
    const n = (agentName || "").toUpperCase();
    if (n.includes("CODING")) return "coding";
    if (n.includes("DOCUMENTATION") || n.includes("DOC")) return "documentation";
    if (n.includes("ANALYSIS")) return "analysis";
    if (n.includes("MISC") || n.includes("SYSTEM")) return "misc";
    return "all"; // show all logs if no specific agent
  }, [agentName]);

  const fetchWorkerStatus = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/logs/worker-status`, { credentials: "include" });
      if (res.ok) {
        const data = await res.json();
        setWorkerStatus(data);
        setActiveTasks(buildActiveTasks(data.queue, data.db_agents));
      }
    } catch (_) { }
  }, []);

  // ── SSE connection for real-time log streaming ──────────────────────────
  // Reconnects whenever agentTag changes or sseKey increments (manual refresh)
  useEffect(() => {
    setSseStatus("connecting");
    setLogs([]);

    const url = `${API_BASE}/api/logs/stream?agent=${encodeURIComponent(agentTag)}&limit=500`;
    const source = new EventSource(url, { withCredentials: true });

    source.onopen = () => setSseStatus("connected");
    source.onerror = () => setSseStatus("error");

    // Initial history — sent once as a JSON array
    source.addEventListener("init", (e) => {
      try {
        const lines = JSON.parse(e.data);
        setLogs(lines);
      } catch (_) { }
    });

    // Individual new lines streamed in real-time
    source.onmessage = (e) => {
      const line = e.data;
      if (!line) return;
      setLogs((prev) => {
        const updated = [...prev, line];
        return updated.length > 2000 ? updated.slice(-2000) : updated;
      });
    };

    return () => source.close();
  }, [agentTag, sseKey]);

  // ── Parse heartbeat & task blocks whenever logs change ──────────────────
  useEffect(() => {
    if (logs.length === 0) return;
    parseHeartbeat(logs);
    setFetchInfo((prev) => ({
      ...prev,
      logCount: logs.length,
      source: "SSE",
      last: new Date().toLocaleTimeString(),
    }));
  }, [logs, parseHeartbeat]);

  // Auto-scroll to bottom when logs change and autoScroll is enabled
  useEffect(() => {
    if (autoScroll && terminalRef.current) {
      terminalRef.current.scrollTop = terminalRef.current.scrollHeight;
    }
  }, [logs, autoScroll]);

  // Detect manual scrolling — pause auto-scroll when user scrolls up,
  // re-enable when they scroll back to the bottom
  const handleTerminalScroll = useCallback(() => {
    if (!terminalRef.current) return;
    const el = terminalRef.current;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 50;
    setAutoScroll(atBottom);
  }, []);

  // Worker-status polling (every 3 s)
  useEffect(() => {
    fetchWorkerStatus();
    const statusInterval = setInterval(fetchWorkerStatus, 3000);
    return () => clearInterval(statusInterval);
  }, [fetchWorkerStatus]);

  const handleRefresh = async () => {
    setIsLoading(true);
    // Re-open SSE connection (clears logs + reconnects)
    setSseKey((k) => k + 1);
    await fetchWorkerStatus();
    setIsLoading(false);
  };

  const displayAgents = workerStatus.db_agents?.length
    ? workerStatus.db_agents
    : workerStatus.workers || [];

  const thisAgent = displayAgents.find((a) =>
    agentName?.toLowerCase().includes((a.specialization || a.name || "").toLowerCase())
  );

  const state =
    thisAgent?.status === "active" || thisAgent?.status === "busy"
      ? "EXECUTING"
      : "IDLE";

  const health = thisAgent?.status === "active" || thisAgent?.status === "idle"
    ? "HEALTHY"
    : thisAgent?.status ? thisAgent.status.toUpperCase() : "HEALTHY";

  const connected = workerStatus.reachable !== false;
  const queueStats = workerStatus.queue || {};
  const totalQueued = typeof queueStats.total_waiting === "number" ? queueStats.total_waiting : 0;
  const totalInFlight = typeof queueStats.total_in_flight === "number" ? queueStats.total_in_flight
    : typeof queueStats.processing === "number" ? queueStats.processing : 0;
  const capQueues = queueStats.capability_queues || {};

  return (
    <div className="min-h-screen bg-[#0b1220] text-white font-mono p-6 pt-40">
      {/* Header */}
      <div className="flex justify-between items-center border-b border-white/10 pb-4 mb-6">
        <div>
          <div className="text-xs text-slate-400 tracking-widest">[AGENT]</div>
          <h1 className="text-xl text-cyan-400 font-bold">{agentName}</h1>
        </div>
        <div className="flex gap-8 text-sm items-start">
          <div>
            <div className="text-slate-400 text-xs">[NODE ID]</div>
            <div>{nodeId}</div>
          </div>
          <div>
            <div className="text-slate-400 text-xs">[STATE]</div>
            <div className={state === "EXECUTING" ? "text-cyan-400 animate-pulse" : "text-blue-400"}>{state}</div>
          </div>
          <div>
            <div className="text-slate-400 text-xs">[HEALTH]</div>
            <div className="flex items-center gap-2 text-green-400">
              <Activity size={16} />
              {health}
            </div>
          </div>
          <div>
            <div className="text-slate-400 text-xs">[MASTER]</div>
            <div className={`flex items-center gap-2 ${connected ? "text-green-400" : "text-red-400"}`}>
              <Wifi size={16} />
              {connected ? "CONNECTED" : "OFFLINE"}
            </div>
          </div>
          <button
            onClick={() => setAutoScroll((v) => !v)}
            className={`px-3 py-1 text-xs rounded border flex items-center gap-2 transition ${autoScroll
              ? "bg-green-900/50 hover:bg-green-700 text-green-300 border-green-500/50"
              : "bg-slate-800/50 hover:bg-slate-700 text-slate-400 border-slate-500/50"
              }`}
          >
            <ArrowDownToLine size={14} />
            {autoScroll ? "AUTO-SCROLL ON" : "AUTO-SCROLL OFF"}
          </button>
          <button
            onClick={handleRefresh}
            disabled={isLoading}
            className="px-3 py-1 bg-blue-900/50 hover:bg-blue-700 text-blue-300 text-xs rounded border border-blue-500/50 flex items-center gap-2 transition disabled:opacity-50"
          >
            <RotateCcw size={14} className={isLoading ? "animate-spin" : ""} />
            {isLoading ? "LOADING…" : "REFRESH"}
          </button>
        </div>
      </div>

      {/* Heartbeat Banner */}
      <div className="mb-6 bg-gradient-to-r from-red-900/30 to-cyan-900/30 border border-white/10 rounded p-4 grid grid-cols-3 divide-x divide-white/10">
        <div className="text-center">
          <div className="text-xs text-slate-400 mb-1">[HEARTBEAT]</div>
          <div className="text-2xl">❤</div>
          <div className={`text-xs mt-1 ${heartbeat.timestamp ? "text-red-400 animate-pulse" : "text-slate-500"}`}>
            {heartbeat.timestamp ? "ACTIVE" : "WAITING"}
          </div>
        </div>
        <div className="text-center">
          <div className="text-xs text-slate-400 mb-1">[CPU]</div>
          <div className="text-3xl font-bold text-red-400">{heartbeat.cpu.toFixed(1)}%</div>
          <div className="w-3/4 mx-auto mt-1 h-1 bg-[#111a2d] rounded">
            <div className="h-1 bg-red-500 rounded transition-all" style={{ width: `${Math.min(heartbeat.cpu, 100)}%` }} />
          </div>
        </div>
        <div className="text-center">
          <div className="text-xs text-slate-400 mb-1">[RAM]</div>
          <div className="text-3xl font-bold text-cyan-400">{heartbeat.ram.toFixed(1)}%</div>
          <div className="w-3/4 mx-auto mt-1 h-1 bg-[#111a2d] rounded">
            <div className="h-1 bg-cyan-500 rounded transition-all" style={{ width: `${Math.min(heartbeat.ram, 100)}%` }} />
          </div>
        </div>
      </div>

      {/* Live Worker Activity Strip */}
      {displayAgents.length > 0 && (
        <div className="mb-6 border border-white/10 rounded bg-[#0f1623] p-4">
          <div className="text-xs text-slate-400 mb-3 tracking-widest">[LIVE WORKER ACTIVITY]</div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            {displayAgents.map((agent) => {
              const agentStatus = agent.status || "idle";
              const spec = agent.specialization || agent.name || "unknown";
              const cpu = typeof agent.cpu === "number" ? agent.cpu : 0;
              const mem = typeof agent.memory === "number" ? agent.memory : 0;
              const agentKey = spec.toLowerCase();
              const lastActivity = [...logs].reverse().find(
                (l) => l.toLowerCase().includes(agentKey) || l.toLowerCase().includes(`worker-${agentKey}`)
              );

              return (
                <div key={agent.id || spec} className="bg-[#0b1220] border border-white/10 rounded p-3 space-y-2">
                  <div className="flex items-center gap-2">
                    <span className={`w-2 h-2 rounded-full flex-shrink-0 ${statusDot(agentStatus)}`} />
                    <span className="text-cyan-300 font-bold text-xs uppercase tracking-wide truncate">
                      {agent.name || `Worker-${spec}`}
                    </span>
                    <span className={`ml-auto text-xs font-mono ${statusColor(agentStatus)}`}>
                      {agentStatus.toUpperCase()}
                    </span>
                  </div>
                  <div className="text-xs text-slate-500">
                    Spec: <span className="text-slate-300">{spec}</span>
                  </div>
                  <div className="space-y-1">
                    <div className="flex items-center gap-2 text-xs">
                      <span className="text-slate-500 w-7">CPU</span>
                      <div className="flex-1 h-1 bg-[#1a2540] rounded">
                        <div className="h-1 bg-red-500 rounded" style={{ width: `${Math.min(cpu, 100)}%` }} />
                      </div>
                      <span className="text-red-400 w-12 text-right">{cpu.toFixed(1)}%</span>
                    </div>
                    <div className="flex items-center gap-2 text-xs">
                      <span className="text-slate-500 w-7">RAM</span>
                      <div className="flex-1 h-1 bg-[#1a2540] rounded">
                        <div className="h-1 bg-cyan-500 rounded" style={{ width: `${Math.min(mem, 100)}%` }} />
                      </div>
                      <span className="text-cyan-400 w-12 text-right">{mem.toFixed(1)}%</span>
                    </div>
                  </div>
                  {lastActivity && (
                    <div className="text-xs text-slate-500 truncate border-t border-white/5 pt-1" title={lastActivity}>
                      ↳ {lastActivity.slice(0, 65)}{lastActivity.length > 65 ? "…" : ""}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Main Layout */}
      <div className="grid grid-cols-4 gap-6">
        {/* Terminal */}
        <div className="col-span-3 flex flex-col gap-0">
          {/* Raw log stream */}
          <div
            ref={terminalRef}
            onScroll={handleTerminalScroll}
            className="bg-[#0f1623] border border-white/10 rounded p-4 h-[510px] overflow-y-auto terminal-scroll font-mono text-xs leading-relaxed"
          >
            {logs.length === 0 ? (
              <div className="text-slate-500">
                Waiting for console output…{" "}
                <span className="text-slate-600">(start_system.py must be running)</span>
              </div>
            ) : (
              logs.map((line, i) => (
                <div key={i} className={`${getLineColor(line)} whitespace-pre-wrap break-all`}>
                  {line}
                </div>
              ))
            )}
          </div>
        </div>

        {/* Side Panel */}
        <div className="bg-[#0f1623] border border-white/10 rounded p-4 space-y-5 overflow-y-auto terminal-scroll h-[600px]">
          {/* Heartbeat */}
          <div className="border-b border-white/10 pb-4">
            <div className="text-xs text-slate-400 mb-2">[HEARTBEAT DATA]</div>
            <div className="text-xs space-y-1">
              <div className="text-red-400">❤ CPU: <span className="text-white font-bold">{heartbeat.cpu.toFixed(1)}%</span></div>
              <div className="text-cyan-400">💾 RAM: <span className="text-white font-bold">{heartbeat.ram.toFixed(1)}%</span></div>
              {heartbeat.timestamp && <div className="text-slate-600 mt-1">Last: {heartbeat.timestamp}</div>}
            </div>
          </div>

          {/* Task Queue */}
          <div className="border-b border-white/10 pb-4">
            <div className="text-xs text-slate-400 mb-2">[TASK QUEUE]</div>
            <div className="text-xs space-y-1">
              <div className="flex justify-between">
                <span className="text-slate-400">In-Flight</span>
                <span className="text-cyan-400 font-bold">{totalInFlight}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Waiting</span>
                <span className="text-yellow-400 font-bold">{totalQueued}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Master</span>
                <span className={connected ? "text-green-400" : "text-red-400"}>
                  {connected ? "8001 ✓" : "OFFLINE"}
                </span>
              </div>
            </div>
            {/* Per-agent current task */}
            {activeTasks.filter((t) => t.status === "busy").length > 0 && (
              <div className="mt-2 space-y-1">
                {activeTasks.filter((t) => t.status === "busy").map((t) => (
                  <div key={t.agentId} className="bg-cyan-900/10 border border-cyan-500/20 rounded px-2 py-1">
                    <div className="flex items-center gap-1">
                      <Loader2 size={8} className="text-cyan-400 animate-spin" />
                      <span className="text-cyan-300 text-xs truncate">{t.name}</span>
                    </div>
                    <div className="text-slate-500 text-xs ml-3">{t.capability}</div>
                    {t.currentTask && (
                      <div className="text-cyan-600 text-xs ml-3 font-mono truncate">{t.currentTask}</div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Agents */}
          <div className="border-b border-white/10 pb-4">
            <div className="text-xs text-slate-400 mb-2">[AGENTS]</div>
            <div className="space-y-2">
              {displayAgents.length === 0 && (
                <div className="text-slate-600 text-xs">No agents registered yet</div>
              )}
              {displayAgents.map((agent) => (
                <div key={agent.id || agent.name} className="text-xs">
                  <div className="flex items-center gap-1">
                    <span className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${statusDot(agent.status)}`} />
                    <span className="text-slate-200 truncate">{agent.name || agent.specialization}</span>
                  </div>
                  <div className={`ml-3 ${statusColor(agent.status)}`}>{(agent.status || "idle").toUpperCase()}</div>
                </div>
              ))}
            </div>
          </div>

          {/* Log stats */}
          <div>
            <div className="text-xs text-slate-500 space-y-0.5">
              <div>{fetchInfo.logCount} lines received</div>
              <div className={sseStatus === "connected" ? "text-green-400" : sseStatus === "error" ? "text-red-400" : "text-yellow-400"}>
                SSE: {sseStatus.toUpperCase()}
              </div>
              {fetchInfo.last && <div>Last update: {fetchInfo.last}</div>}
              <div>Source: {fetchInfo.source}</div>
            </div>
          </div>
        </div>
      </div>

      {/* Footer */}
      <div className="mt-6 border-t border-white/10 pt-4 text-xs flex justify-between text-slate-400">
        <div className="flex items-center gap-4">
          <span>
            MASTER:{" "}
            <span className={connected ? "text-green-400" : "text-red-400"}>
              {connected ? "CONNECTED" : "OFFLINE"}
            </span>
          </span>
          <span>
            STREAM:{" "}
            <span className={sseStatus === "connected" ? "text-green-400" : sseStatus === "error" ? "text-red-400" : "text-yellow-400"}>
              {sseStatus.toUpperCase()}
            </span>
          </span>
          {heartbeat.timestamp && (
            <span className="text-pink-400 animate-pulse">● HEARTBEAT ACTIVE</span>
          )}
        </div>
        <div>SYS TIME: {new Date().toLocaleTimeString()}</div>
      </div>
    </div>
  );
};

export default AgentTerminal;
