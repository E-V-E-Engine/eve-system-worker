"""
Logs Router - Retrieve logs from workers/master controller
"""

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import StreamingResponse
from core.database import get_connection
from core.console_capture import get_console_logs
from api.deps import require_admin
from api.routers.tasks import _get_master_url
from core.config import INTERNAL_API_KEY
from secrets import compare_digest
from typing import List, Optional
import os
import json
import asyncio
try:
    import requests as http_requests
except ImportError:
    http_requests = None

# Path to subprocess log file — computed here to avoid circular import with main.py
# logs.py is at backend/api/routers/logs.py → 2 dirname calls = backend/
_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.basename(_BACKEND_DIR) != "backend":
    _BACKEND_DIR = os.path.join(_BACKEND_DIR, "backend")

_SUBPROCESS_LOG_FILE = os.path.join(_BACKEND_DIR, "subprocess_output.log")

# Simple cache for worker-status DB query (refreshed at most every 5s)
import time as _time
_worker_cache = {"data": [], "ts": 0}

router = APIRouter(prefix="/api/logs", tags=["logs"])
admin_router = APIRouter(dependencies=[Depends(require_admin)])

# ─────────────────────────────────────────────────────────────
# Agent log filter — mirrors the frontend filterForAgent logic
# ─────────────────────────────────────────────────────────────
def _agent_filter(line: str, agent: str) -> bool:
    """Return True if *line* should appear in the given agent's terminal.

    When a specific agent is requested only lines stamped with that agent's
    prefix by start_system.py's _forward_output() are shown.  This gives each
    terminal an isolated view of its own worker output (tasks, heartbeats,
    errors) with no cross-contamination from other agents or general startup
    messages.

    agent='all'  → everything passes through (used by any master/global view)
    """
    if not agent or agent == "all":
        return True
    l = line.lower()
    a = agent.lower()
    if a == "documentation":
        return "[documentation]" in l or "[doc]" in l
    if a == "misc":
        # Everything NOT stamped with a known worker prefix:
        # master controller output, startup messages, capture threads, etc.
        return not (
            "[coding]" in l
            or "[documentation]" in l
            or "[doc]" in l
            or "[analysis]" in l
        )
    return f"[{a}]" in l

# Global reference to subprocess logs getter (set by main.py)
_get_subprocess_logs = None

def set_subprocess_logger(getter_func):
    """Set the subprocess log getter function (called by main.py)"""
    global _get_subprocess_logs
    _get_subprocess_logs = getter_func

def get_subprocess_logs(limit: int = 200):
    """Get subprocess logs if available"""
    if _get_subprocess_logs:
        return _get_subprocess_logs(limit)
    return []


from pydantic import BaseModel

class LogIngestPayload(BaseModel):
    message: str

@router.post("/ingest")
def ingest_remote_log(payload: LogIngestPayload, x_internal_key: str = Header(default="")):
    """Receive logs from remote workers via HTTP and append to local EVE logs"""
    if not INTERNAL_API_KEY or not compare_digest(x_internal_key.encode(), INTERNAL_API_KEY.encode()):
        raise HTTPException(status_code=401, detail="Invalid worker credentials")
    try:
        message = payload.message
        if not message:
            return {"status": "ignored"}

        mode = "a" if os.path.exists(_SUBPROCESS_LOG_FILE) else "w"
        with open(_SUBPROCESS_LOG_FILE, mode, encoding="utf-8") as f:
            f.write(message + "\n")
            f.flush()

        return {"status": "ok"}
    except Exception as e:
        print(f"Error ingesting log: {e}")
        return {"status": "error", "detail": str(e)}


@admin_router.get("/subprocess-status")
def subprocess_status():
    """Check subprocess capture status and show sample logs"""
    try:
        subprocess_logs = get_subprocess_logs(500)
        return {
            "status": "capturing",
            "total_captured": len(subprocess_logs),
            "sample_first_5": subprocess_logs[:5] if subprocess_logs else [],
            "sample_last_5": subprocess_logs[-5:] if subprocess_logs else [],
            "all_logs": subprocess_logs,
            "timestamp": __import__('datetime').datetime.now().isoformat()
        }
    except Exception as e:
        return {
            "status": "error",
            "error": str(e),
            "timestamp": __import__('datetime').datetime.now().isoformat()
        }


@admin_router.get("/subprocess-stats")
def subprocess_stats():
    """Get detailed subprocess capture statistics"""
    try:
        # Use the module-level path constant (avoids circular import from main)
        log_file_exists = os.path.exists(_SUBPROCESS_LOG_FILE)
        log_file_size = 0
        log_file_lines = 0
        if log_file_exists:
            log_file_size = os.path.getsize(_SUBPROCESS_LOG_FILE)
            try:
                with open(_SUBPROCESS_LOG_FILE, 'r', encoding='utf-8', errors='ignore') as f:
                    log_file_lines = len(f.readlines())
            except Exception:
                pass

        subprocess_logs = get_subprocess_logs(1000)

        return {
            "pipe_capture": {
                "lines_captured": len(subprocess_logs),
                "sample": subprocess_logs[-3:] if subprocess_logs else []
            },
            "log_file": {
                "path": _SUBPROCESS_LOG_FILE,
                "exists": log_file_exists,
                "size_bytes": log_file_size,
                "lines": log_file_lines
            },
            "timestamp": __import__('datetime').datetime.now().isoformat()
        }
    except Exception as e:
        return {
            "status": "error",
            "error": str(e),
            "timestamp": __import__('datetime').datetime.now().isoformat()
        }


@admin_router.get("/worker/{worker_name}")
def get_worker_logs(
    worker_name: str,
    limit: int = 50,
    user=None  # Optional - can be public
):
    """Get recent logs for a specific worker (coding, documentation, analysis)"""

    valid_workers = ["coding", "documentation", "analysis"]
    if worker_name.lower() not in valid_workers:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid worker. Must be one of: {', '.join(valid_workers)}"
        )

    con = get_connection()
    cur = con.cursor()

    try:
        # Query system_logs table for recent logs from this worker
        cur.execute(
            """
            SELECT log_id, log_type, message, timestamp, agent_id
            FROM system_logs
            WHERE message LIKE %s OR agent_id IN (
                SELECT agent_id FROM ai_agents WHERE agent_name LIKE %s
            )
            ORDER BY timestamp DESC
            LIMIT %s
            """,
            (f"%{worker_name}%", f"%{worker_name}%", limit)
        )

        rows = cur.fetchall()
        logs = [
            {
                "id": row["log_id"],
                "type": row["log_type"],
                "message": row["message"],
                "timestamp": row["timestamp"].isoformat() if row["timestamp"] else None,
                "agent_id": row["agent_id"],
            }
            for row in rows
        ]

        return {"worker": worker_name, "logs": logs}

    except Exception as e:
        print(f"Error fetching logs: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch logs")
    finally:
        cur.close()
        con.close()


@admin_router.get("/system")
def get_system_logs(limit: int = 100, log_type: Optional[str] = None):
    """Get recent system logs"""

    con = get_connection()
    cur = con.cursor()

    try:
        if log_type:
            cur.execute(
                """
                SELECT log_id, log_type, message, timestamp, agent_id
                FROM system_logs
                WHERE log_type = %s
                ORDER BY timestamp DESC
                LIMIT %s
                """,
                (log_type, limit)
            )
        else:
            cur.execute(
                """
                SELECT log_id, log_type, message, timestamp, agent_id
                FROM system_logs
                ORDER BY timestamp DESC
                LIMIT %s
                """,
                (limit,)
            )

        rows = cur.fetchall()
        logs = [
            {
                "id": row["log_id"],
                "type": row["log_type"],
                "message": row["message"],
                "timestamp": row["timestamp"].isoformat() if row["timestamp"] else None,
                "agent_id": row["agent_id"],
            }
            for row in rows
        ]

        return {"logs": logs}

    except Exception as e:
        print(f"Error fetching system logs: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch system logs")
    finally:
        cur.close()
        con.close()


@admin_router.get("/console")
def get_console_output(limit: int = 300):
    """Get real-time console output from the system (combined FastAPI + subprocess output)"""
    try:
        # Get subprocess logs (from E.V.E system - master + workers)
        subprocess_logs = get_subprocess_logs(limit)

        # Get FastAPI console logs (uvicorn access logs, print statements, etc.)
        fastapi_logs = get_console_logs(limit)

        # Merge both sources — subprocess first, then add unique console lines
        seen = set(subprocess_logs) if subprocess_logs else set()
        all_logs = list(subprocess_logs) if subprocess_logs else []
        for line in (fastapi_logs or []):
            if line not in seen:
                seen.add(line)
                all_logs.append(line)

        # Keep only the most recent `limit` lines
        all_logs = all_logs[-limit:]

        source = "both" if subprocess_logs and fastapi_logs else ("subprocess" if subprocess_logs else "fastapi")

        return {
            "console_logs": all_logs,
            "count": len(all_logs),
            "source": source,
            "status": "success",
            "timestamp": __import__('datetime').datetime.now().isoformat()
        }
    except Exception as e:
        print(f"Error fetching console logs: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch console logs")


@admin_router.get("/console-debug")
def debug_console_output():
    """Debug endpoint - get ALL console logs and info"""
    try:
        logs = get_console_logs(1000)  # Get all
        return {
            "total_logs": len(logs),
            "first_5": logs[:5] if logs else [],
            "last_5": logs[-5:] if logs else [],
            "all_logs": logs,
            "timestamp": __import__('datetime').datetime.now().isoformat()
        }
    except Exception as e:
        print(f"Error in debug endpoint: {e}")
        raise HTTPException(status_code=500, detail="Debug failed")


@admin_router.get("/console-test")
def test_console_logging():
    """Test endpoint - verify console capture is working"""
    try:
        # Print test messages
        print("[TEST] Console capture test message 1")
        print("[TEST] Console capture test message 2")
        print(f"[TEST] Test timestamp: {__import__('datetime').datetime.now().isoformat()}")

        # Return all logs
        logs = get_console_logs(100)
        return {
            "status": "test_executed",
            "total_logs": len(logs),
            "recent_logs": logs[-10:] if logs else [],
            "timestamp": __import__('datetime').datetime.now().isoformat()
        }
    except Exception as e:
        print(f"Error in test endpoint: {e}")
        raise HTTPException(status_code=500, detail="Test failed")


@admin_router.get("/system-metrics")
def get_system_metrics():
    """Get current system metrics (CPU, Memory)"""
    try:
        import psutil

        # CPU usage (percentage)
        cpu_percent = psutil.cpu_percent(interval=0.1)

        # Memory usage (percentage)
        memory = psutil.virtual_memory()
        memory_percent = memory.percent

        return {
            "cpu": round(cpu_percent, 2),
            "memory": round(memory_percent, 2),
            "timestamp": __import__('datetime').datetime.now().isoformat()
        }
    except Exception as e:
        print(f"Error fetching system metrics: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch system metrics")


# Cache for /agents-metrics — refresh every 30 seconds (reduced from 5s to save DB connections)
_agents_metrics_cache: dict = {"data": None, "ts": 0}

# Cache for performance metrics file — refresh every 60 seconds
_perf_metrics_cache: dict = {"data": {}, "ts": 0}

# Cache for master queue — refresh every 5 seconds
_master_queue_cache: dict = {"data": ({}, {}), "ts": 0}

# Map DB capability name → frontend agent id used in dashboardReducer.js
_CAP_TO_FRONTEND_ID = {
    "coding": "code",
    "documentation": "doc",
    "analysis": "analysis",
}

# Canonical label displayed in performance_metrics.json for each capability
_CAP_TO_PERF_KEY = {
    "coding": "Worker-Coding",
    "documentation": "Worker-Documentation",
    "analysis": "Worker-Analysis",
}

_PERF_METRICS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "master_controller", "performance_metrics.json"
)


def _load_perf_metrics() -> dict:
    """Calculate real performance metrics from execution_results table."""
    global _perf_metrics_cache
    now = _time.time()
    # Cache for 60 seconds to reduce DB queries
    if _perf_metrics_cache["ts"] > 0 and _perf_metrics_cache["data"] and (now - _perf_metrics_cache["ts"]) < 60:
        return _perf_metrics_cache["data"]

    con = None
    cur = None
    try:
        con = get_connection()
        cur = con.cursor()

        # Fetch real execution times from execution_results, grouped by capability
        cur.execute("""
            SELECT
                a.capability,
                ROUND(AVG(EXTRACT(EPOCH FROM (r.completed_at - t.created_at))), 2) as avg_exec_time_s,
                COUNT(*) as total_tasks,
                SUM(CASE WHEN r.success = true THEN 1 ELSE 0 END) as success_count
            FROM execution_results r
            JOIN user_tasks t ON r.task_id = t.task_id
            JOIN ai_agents a ON r.agent_id = a.agent_id
            WHERE r.completed_at > NOW() - INTERVAL '24 hours'
            GROUP BY a.capability
        """)

        rows = cur.fetchall() or []
        result = {}

        for row in rows:
            cap = row.get("capability", "").lower() if row else ""
            avg_s = float(row.get("avg_exec_time_s") or 0.0) if row else 0.0
            total = int(row.get("total_tasks") or 0) if row else 0
            success = int(row.get("success_count") or 0) if row else 0

            uptime = (success / max(1, total) * 100) if total > 0 else 100.0

            # Map capability to perf key
            perf_key = _CAP_TO_PERF_KEY.get(cap, f"Worker-{cap.title()}")

            result[perf_key] = {
                "avg_response_time": avg_s,
                "total_tasks": total,
                "success_count": success,
                "uptime_percentage": round(uptime, 1)
            }

        _perf_metrics_cache["data"] = result
        _perf_metrics_cache["ts"] = now
        return result

    except Exception as e:
        print(f"[PERF] Error calculating metrics from DB: {e}")
        # Return cached data or empty dict (never fake data)
        return _perf_metrics_cache["data"] if _perf_metrics_cache["ts"] > 0 and _perf_metrics_cache["data"] else {}
    finally:
        if cur:
            cur.close()
        if con:
            con.close()


def _fetch_master_queue() -> tuple:
    """Return (capability_queues, agents) from master controller with caching."""
    global _master_queue_cache
    now = _time.time()
    # Cache master queue for 5 seconds to reduce HTTP calls
    if (now - _master_queue_cache["ts"]) < 5:
        return _master_queue_cache["data"]

    if not http_requests:
        return {}, {}
    try:
        from core.config import INTERNAL_API_KEY
        headers = {"X-Internal-Key": INTERNAL_API_KEY} if INTERNAL_API_KEY else {}
        r = http_requests.get(f"{_get_master_url()}/queue/stats", headers=headers, timeout=1)
        if r.ok:
            data = r.json()
            result = (data.get("capability_queues", {}), data.get("agents", {}))
            _master_queue_cache["data"] = result
            _master_queue_cache["ts"] = now
            return result
    except Exception:
        pass
    return _master_queue_cache["data"] if _master_queue_cache["ts"] > 0 else ({}, {})


def _fetch_master_agent_statuses() -> dict:
    """Return {capability: status_str} from /diagnostics worker_health."""
    if not http_requests:
        return {}
    try:
        from core.config import INTERNAL_API_KEY
        headers = {"X-Internal-Key": INTERNAL_API_KEY} if INTERNAL_API_KEY else {}
        r = http_requests.get(f"{_get_master_url()}/diagnostics", headers=headers, timeout=1)
        if r.ok:
            diag = r.json()
            result = {}
            for _wid, info in diag.get("worker_health", {}).items():
                if not isinstance(info, dict):
                    continue
                caps = info.get("capabilities") or []
                for cap in caps:
                    result[cap.lower()] = info.get("status", "idle")
            return result
    except Exception:
        pass
    return {}


@admin_router.get("/agents-metrics")
def get_agents_metrics():
    """Get real metrics for all agents — combines DB, performance_metrics.json
    and live master-controller queue stats."""
    global _agents_metrics_cache
    now = _time.time()
    # Increased cache to 30s to reduce DB connection exhaustion on Aiven free-tier
    if _agents_metrics_cache["data"] is not None and (now - _agents_metrics_cache["ts"]) < 30:
        return _agents_metrics_cache["data"]

    # Pre-emptively update timestamp to prevent cache stampedes under heavy simultaneous load
    _agents_metrics_cache["ts"] = now

    # ── Pull live data concurrently (best-effort) ─────────────────────────
    # Run the two HTTP calls to master:8001 in parallel so they don't add
    # latency sequentially (each has a 0.5s timeout → max 0.5s total wait).
    import concurrent.futures as _cf
    perf_metrics = _load_perf_metrics()   # DB query, cached 60s
    with _cf.ThreadPoolExecutor(max_workers=2) as pool:
        f_queue = pool.submit(_fetch_master_queue)
        f_status = pool.submit(_fetch_master_agent_statuses)
        try:
            cap_queues, queue_agents = f_queue.result(timeout=1)
        except Exception:
            cap_queues, queue_agents = {}, {}
        try:
            cap_statuses = f_status.result(timeout=1)
        except Exception:
            cap_statuses = {}

    con = None
    cur = None
    try:
        con = get_connection()
        cur = con.cursor()

        cur.execute(
            """
            SELECT agent_id, agent_name, capability, status,
                   last_heartbeat, cpu_usage, memory_usage,
                   COALESCE(avg_execution_time, 0) AS avg_execution_time
            FROM ai_agents
            WHERE LOWER(capability) != 'gemini'
            ORDER BY agent_id
            """
        )
        agents = cur.fetchall()
        result = []

        for agent in agents:
            cap = (agent.get("capability") or "unknown").lower()

            # ── Active tasks: check multiple sources ─────────────────────
            q_stats = cap_queues.get(cap, {})
            active_tasks = int(q_stats.get("processing", 0)) + int(q_stats.get("waiting", 0))

            # Check the queue's per-agent status (tracks busy/current_task)
            # Agent names in queue: "Worker-Coding", db name: "Worker-Coding"
            agent_name_key = agent.get("agent_name", "")
            queue_agent_info = queue_agents.get(agent_name_key, {})
            queue_agent_status = queue_agent_info.get("status", "idle") if isinstance(queue_agent_info, dict) else "idle"
            queue_has_task = queue_agent_info.get("current_task") if isinstance(queue_agent_info, dict) else None

            # Also check diagnostics worker_health status
            live_status = cap_statuses.get(cap, agent.get("status", "idle"))

            # Detect busy from any source
            is_busy = (
                live_status == "busy"
                or queue_agent_status == "busy"
                or bool(queue_has_task)
                or agent.get("status") == "busy"
            )
            if active_tasks == 0 and is_busy:
                active_tasks = 1

            # ── avgResponseTime: prefer execution_results window, fall back to
            #    ai_agents.avg_execution_time so workers with older tasks still show data
            perf_key = _CAP_TO_PERF_KEY.get(cap)
            perf = perf_metrics.get(perf_key, {}) if perf_key else {}
            avg_rt_s = float(perf.get("avg_response_time") or 0.0)
            if avg_rt_s == 0.0:
                # Fallback: use the running average stored directly on the agent row
                avg_rt_s = float(agent.get("avg_execution_time") or 0.0)
            avg_rt_ms = round(avg_rt_s * 1000)  # 0 → frontend shows "—", >0 shows real value

            # ── Success rate ──────────────────────────────────────────────
            success_rate = perf.get("uptime_percentage") or (
                round(
                    float(perf.get("success_count", 0)) /
                    max(float(perf.get("total_tasks", 1)), 1) * 100, 1
                )
            )

            # ── State: prefer live master data, fall back to DB status ────
            state = "Executing" if is_busy else "Idle"

            health = "healthy" if agent.get("status") in ("idle", "busy", "active") else "warning"

            result.append({
                # Use a deterministic frontend id so reducer matching works
                "id": _CAP_TO_FRONTEND_ID.get(cap, cap),
                "name": agent["agent_name"],
                "specialization": cap,
                "state": state,
                "health": health,
                "activeTasks": active_tasks,
                "avgResponseTime": avg_rt_ms,
                "successRate": round(float(success_rate), 1),
                "cpuUtilization": float(agent.get("cpu_usage") or 0),
                "memoryUsage": float(agent.get("memory_usage") or 0),
                "description": f"Specializes in {cap}",
            })

        payload = {"agents": result}
        _agents_metrics_cache["data"] = payload
        _agents_metrics_cache["ts"] = now
        return payload

    except Exception as e:
        print(f"Error fetching agents metrics: {e}")
        if _agents_metrics_cache["data"] is not None:
            return _agents_metrics_cache["data"]
        return {"agents": []}
    finally:
        if cur:
            cur.close()
        if con:
            con.close()


@admin_router.get("/logfile")
def get_logfile_output(limit: int = 1000):
    """Read subprocess_output.log from disk, fall back to in-memory capture"""
    # Try disk file first
    if os.path.exists(_SUBPROCESS_LOG_FILE):
        try:
            with open(_SUBPROCESS_LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
                all_lines = f.readlines()
            lines = [l.rstrip("\n\r") for l in all_lines[-limit:] if l.strip()]
            if lines:
                return {"lines": lines, "count": len(lines), "source": "logfile"}
        except Exception:
            pass

    # Fall back to in-memory buffer captured via PIPE
    mem_logs = get_subprocess_logs(limit)
    if mem_logs:
        return {"lines": mem_logs, "count": len(mem_logs), "source": "pipe"}

    # Final fallback: FastAPI's own captured console output
    fastapi_logs = get_console_logs(limit)
    return {"lines": fastapi_logs, "count": len(fastapi_logs), "source": "fastapi"}


@admin_router.get("/stream")
async def stream_agent_logs(agent: str = "all", limit: int = 500):
    """Real-time Server-Sent Events stream of logs for a specific agent.

    Query params:
      agent  - one of: coding | documentation | analysis | all  (default: all)
      limit  - number of historical lines to send on connect    (default: 500)

    SSE events emitted:
      event: init   data: JSON array of historical lines  (sent once on connect)
      data: <line>                                         (one per new log line)
      : ping                                               (keep-alive comment)
    """

    async def event_generator():
        # ── Initial history ───────────────────────────────────────────────
        initial: list = []
        file_pos: int = 0

        if os.path.exists(_SUBPROCESS_LOG_FILE):
            try:
                file_pos = os.path.getsize(_SUBPROCESS_LOG_FILE)
                with open(_SUBPROCESS_LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
                    raw = f.readlines()
                initial = [ln.rstrip("\n\r") for ln in raw[-limit:] if ln.strip()]
            except Exception:
                file_pos = 0

        # Fallback to in-memory capture if log file is empty / missing
        if not initial:
            initial = get_subprocess_logs(limit)

        filtered_initial = [ln for ln in initial if _agent_filter(ln, agent)]

        # Send the full history in one JSON batch so the frontend sets state atomically
        yield f"event: init\ndata: {json.dumps(filtered_initial, ensure_ascii=False)}\n\n"

        # ── Tail for new lines ────────────────────────────────────────────
        while True:
            await asyncio.sleep(0.25)

            new_lines: list = []
            if os.path.exists(_SUBPROCESS_LOG_FILE):
                try:
                    cur_size = os.path.getsize(_SUBPROCESS_LOG_FILE)
                    if cur_size > file_pos:
                        with open(
                            _SUBPROCESS_LOG_FILE, "r", encoding="utf-8", errors="replace"
                        ) as f:
                            f.seek(file_pos)
                            chunk = f.read()
                        file_pos = cur_size
                        new_lines = [
                            ln.rstrip("\n\r") for ln in chunk.splitlines() if ln.strip()
                        ]
                except Exception:
                    pass

            for line in new_lines:
                if _agent_filter(line, agent):
                    safe = line.replace("\n", " ").replace("\r", " ")
                    yield f"data: {safe}\n\n"

            # SSE comment — keeps connection alive when no new data
            yield ": ping\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# Global cache for the entire worker-status response to prevent master controller overload
_full_worker_status_cache = {"data": None, "ts": 0}

@admin_router.get("/worker-status")
def get_worker_status():
    """Proxy master controller endpoints to get live worker + task data"""
    global _full_worker_status_cache
    now = _time.time()

    # Return cached response if less than 15 seconds old
    if _full_worker_status_cache["data"] is not None and (now - _full_worker_status_cache["ts"]) < 15:
        return _full_worker_status_cache["data"]

    # Pre-emptively update timestamp to prevent stampedes
    _full_worker_status_cache["ts"] = now

    master_url = "http://localhost:8001"
    result = {
        "workers": [],
        "diagnostics": {},
        "queue": {},
        "reachable": False
    }

    if http_requests:
        try:
            from core.config import INTERNAL_API_KEY
            headers = {"X-Internal-Key": INTERNAL_API_KEY} if INTERNAL_API_KEY else {}

            # /list_workers
            r = http_requests.get(f"{master_url}/list_workers", headers=headers, timeout=2)
            if r.ok:
                data = r.json()
                result["list_workers"] = data
                result["reachable"] = True
                result["workers_raw"] = data.get("router_stats", {})
                result["performance"] = data.get("performance_insights", {})

            # /diagnostics — has worker_health with per-worker status
            r2 = http_requests.get(f"{master_url}/diagnostics", headers=headers, timeout=2)
            if r2.ok:
                diag = r2.json()
                result["diagnostics"] = diag
                worker_health = diag.get("worker_health", {})
                workers_detail = []
                for worker_id, info in worker_health.items():
                    if isinstance(info, dict):
                        workers_detail.append({
                            "id": worker_id,
                            "status": info.get("health_status", "unknown"),
                            "consecutive_failures": info.get("consecutive_failures", 0),
                            "total_failures": info.get("total_failures", 0),
                            "last_seen": info.get("last_heartbeat"),
                            "task_status": info.get("status", "idle"),
                        })
                result["workers"] = workers_detail

            # /queue/stats
            r3 = http_requests.get(f"{master_url}/queue/stats", headers=headers, timeout=2)
            if r3.ok:
                result["queue"] = r3.json()

        except Exception as e:
            result["error"] = str(e)
    else:
        result["error"] = "requests library not available"

    # Pull agents from DB — cached for 5 seconds to avoid pool exhaustion
    now = _time.time()
    if now - _worker_cache["ts"] >= 30:  # Cache for 30s to reduce DB hits
        # Pre-emptively set timestamp to avoid cache stampede from simultaneous frontend requests
        _worker_cache["ts"] = now
        con = None
        cur = None
        try:
            con = get_connection()
            cur = con.cursor()
            cur.execute("""
                SELECT agent_id, agent_name, capability, status,
                       last_heartbeat, cpu_usage, memory_usage
                FROM ai_agents
                WHERE LOWER(capability) != 'gemini'
                ORDER BY agent_id
            """)
            rows = cur.fetchall()
            _worker_cache["data"] = [
                {
                    "id": row["agent_id"],
                    "name": row["agent_name"],
                    "specialization": row["capability"],
                    "status": row["status"],
                    "last_heartbeat": row["last_heartbeat"].isoformat() if row["last_heartbeat"] else None,
                    "cpu": float(row["cpu_usage"] or 0),
                    "memory": float(row["memory_usage"] or 0),
                }
                for row in rows
            ]
            _worker_cache["ts"] = now
        except Exception as e:
            result["db_error"] = str(e)
        finally:
            if cur:
                cur.close()
            if con:
                con.close()

    result["db_agents"] = _worker_cache["data"]

    # Save to top-level cache
    _full_worker_status_cache["data"] = result

    return result


router.include_router(admin_router)
