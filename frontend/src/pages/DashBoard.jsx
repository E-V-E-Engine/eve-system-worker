import { API_BASE } from "../api/client";
import React, { useEffect, useReducer, useRef, useState } from "react";
import MasterHeader from "../components/MasterDashboard/MasterHeader.jsx";
import PerformanceGraph from "../components/MasterDashboard/PerformanceGraph";
import AgentStatusCard from "../components/MasterDashboard/AgentStatusCard";
import { dashboardReducer, initialState } from "../state/dashboardReducer";

const Dashboard = () => {
  const [state, dispatch] = useReducer(dashboardReducer, initialState);
  const intervalRef = useRef(null);
  const abortRef = useRef(null);
  const [headerMetrics, setHeaderMetrics] = useState({ throughput: 0, latency: 0, heartbeat: new Date() });

  // Single fetch source for all dashboard data — 1s interval
  useEffect(() => {
    const fetchAndDispatch = async () => {
      // Cancel any previous in-flight request
      if (abortRef.current) abortRef.current.abort();
      abortRef.current = new AbortController();

      try {
        const response = await fetch(`${API_BASE}/api/logs/agents-metrics`, {
          credentials: "include",
          signal: abortRef.current.signal,
        });
        if (response.ok) {
          const data = await response.json();
          if (data.agents && data.agents.length > 0) {
            dispatch({ type: "UPDATE_DATA_FROM_REAL", payload: data.agents });
            // Compute header metrics here — no second fetch needed
            const throughput = data.agents.reduce((sum, a) => sum + (a.activeTasks || 0), 0);
            const latency = Math.round(
              data.agents.reduce((sum, a) => sum + (a.avgResponseTime || 0), 0) / data.agents.length
            );
            setHeaderMetrics({ throughput, latency, heartbeat: new Date() });
            return;
          }
        }
      } catch (error) {
        if (error.name !== "AbortError") {
          console.error("Failed to fetch real agent metrics:", error);
        }
      }

      // Fallback: no real data — push a zeroed tick
      dispatch({ type: "UPDATE_DATA" });
      setHeaderMetrics(prev => ({ ...prev, heartbeat: new Date() }));
    };

    fetchAndDispatch();
    // Reduced from 1s to 5s to match backend cache TTL — reduces unnecessary network requests
    intervalRef.current = setInterval(fetchAndDispatch, 5000);

    return () => {
      clearInterval(intervalRef.current);
      if (abortRef.current) abortRef.current.abort();
    };
  }, []);

  return (
    <div className="relative min-h-screen pb-20 bg-[#0b1220] text-white pt-40">

      {/* Scanline overlay */}
      <div className="scanlines" />

      {/* Master Header */}
      <MasterHeader
        systemStatus={state.systemStatus}
        masterNodeId={state.masterNodeId}
        agents={state.agents}
        throughput={headerMetrics.throughput}
        latency={headerMetrics.latency}
        heartbeat={headerMetrics.heartbeat}
      />

      {/* Main Content */}
      <div className="max-w-[1600px] mx-auto p-4 md:p-6 space-y-6">

        {/* Performance Graph */}
        <div className="fade-in">
          <PerformanceGraph
            agents={state.agents}
            selectedMetric={state.selectedMetric}
            visibleAgents={state.visibleAgents}
            onMetricChange={(metric) =>
              dispatch({ type: "SET_METRIC", payload: metric })
            }
            onToggleAgent={(agentId) =>
              dispatch({ type: "TOGGLE_AGENT", payload: agentId })
            }
          />
        </div>

        {/* Agent Status Cards */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 md:gap-6 fade-in">
          {state.agents.map((agent) => (
            <AgentStatusCard key={agent.id} agent={agent} />
          ))}
        </div>
      </div>

    </div>
  );
};

export default Dashboard;
