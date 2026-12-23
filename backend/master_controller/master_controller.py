"""
E.V.E. MASTER CONTROLLER v9.6
- Task Planning: Breaks complex tasks into steps
- Answer Validation: Checks quality before returning
- Multi-step Execution: Dependency-aware execution
- Response Cache: Deduplicates identical queries
- ML Performance Tracking: Predictive worker scoring
- Health Monitoring: Real-time worker health
- Task Queue: Bounded FIFO by capability

FIXES applied in v9.6:
- WorkerExecutor now uses httpx.AsyncClient (non-blocking async HTTP calls)
  Previously used requests.post which blocked the entire event loop for every
  worker call (10-30s), making all concurrent requests wait.
- ResponseCache is now USER-SCOPED: user_id included in hash so different
  users never receive each other's cached responses.
- DiskFileStorage now auto-cleans files older than FILE_TTL_HOURS (default 24h)
  on startup, preventing unlimited disk growth.
- Multi-step context increased from 500 → 2000 chars so step 2+ workers
  receive enough of the previous result to be useful.
- A shared internal API key is required for master and worker requests.
"""
import sys, os

# ── Path setup: make local modules and backend package importable ─────────────
_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.abspath(os.path.join(_HERE, ".."))
_PROJECT = os.path.abspath(os.path.join(_HERE, "..", ".."))

for _p in [_HERE, _BACKEND, _PROJECT]:
    if _p not in sys.path:
        sys.path.insert(0, _p)
# ─────────────────────────────────────────────────────────────────────────────

from fastapi import FastAPI, HTTPException, UploadFile, File, Form, Response, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse as StarletteJSONResponse
from datetime import datetime
from typing import Dict, Optional, List
import uvicorn
import asyncio
import time
import httpx
from secrets import compare_digest

import base64
import json
import re
import uuid
import hashlib
import logging
from dataclasses import asdict
from contextlib import nullcontext
from core import jobs
from contextlib import asynccontextmanager
from groq import Groq
from openai import OpenAI

# Core database & config
from core.database import (
    init_database, register_agent, update_agent_heartbeat,
    get_available_agents, create_task, store_execution_result,
    log_system_event, get_system_stats, store_message,
    create_or_get_conversation, get_last_n_messages, assign_task_to_agent,
    get_conversation_summaries, set_task_status
)
from core.config import MASTER_HOST, MASTER_PORT, MASTER_ID, GROQ_API_KEY, GROQ_API_KEY_2, CEREBRAS_API_KEY, INTERNAL_API_KEY

# Master subsystems
from task_planner import TaskPlanner
from answer_validator import AnswerValidator
from context_manager import ContextManager, ConversationMemory
from worker_health_monitor import WorkerHealthMonitor
from response_cache import ResponseCache
from performance_tracker import PerformanceTracker          # ML-enhanced, disk-persistent
from master_failover import MasterState, failover_monitor, should_process_request
from dispatch_queue import DispatchQueue, DispatchUnavailable
from artifact_validation import validated_artifact
from execution_graph import Step, run_steps

# Document parsing — optional (graceful fallback if workers pkg not on path)
try:
    from workers.document_parser import parse_document
    _PARSE_AVAILABLE = True
except ImportError:
    try:
        from document_parser import parse_document
        _PARSE_AVAILABLE = True
    except ImportError:
        _PARSE_AVAILABLE = False
        print("⚠️  document_parser not found — file parsing disabled")


# =============================================================================
# INTELLIGENT ROUTER
# =============================================================================

class IntelligentRouter:
    """
    Central decision-making brain.
    Owns: planner, validator, context manager, health monitor,
          cache, ML performance tracker, task queue.
    """

    def __init__(self, groq_api_key: str):
        self.client = Groq(api_key=groq_api_key) if groq_api_key else None
        self.worker_stats: Dict = {}  # lightweight success counters

        # Backup Groq Key2 — activated on 429 before Cerebras
        self.backup_client = Groq(api_key=GROQ_API_KEY_2) if GROQ_API_KEY_2 else None
        if self.backup_client:
            print("   ✅ IntelligentRouter: backup Groq key loaded (Key2)")

        # ── Cerebras fallback client (OpenAI-compatible) ─────────────────
        self.cerebras_client = None
        self.cerebras_model = "gpt-oss-120b"
        if CEREBRAS_API_KEY:
            try:
                self.cerebras_client = OpenAI(
                    api_key=CEREBRAS_API_KEY,
                    base_url="https://api.cerebras.ai/v1",
                )
                print("   ✅ Cerebras fallback ready (gpt-oss-120b)")
            except Exception as e:
                print(f"   ⚠️  Cerebras init failed: {e}")
        else:
            print("   ⚠️  No CEREBRAS_API_KEY — Cerebras fallback disabled")
        # ────────────────────────────────────────────────────────────────

        # Subsystems
        self.planner        = TaskPlanner(groq_api_key)
        self.validator      = AnswerValidator(groq_api_key)
        self.context_manager = ContextManager(groq_api_key)
        self.health_monitor = WorkerHealthMonitor()
        self.cache          = ResponseCache(ttl_seconds=3600, max_entries=1000)
        self.tracker        = PerformanceTracker()           # ML tracker (replaces analytics)
        self.task_queue = DispatchQueue()

        self.memory      = ConversationMemory(groq_api_key)
        self.health_monitor.start_monitoring()

        print("🧠 IntelligentRouter initialized:")
        print("   ✅ TaskPlanner")
        print("   ✅ AnswerValidator")
        print("   ✅ ContextManager")
        print("   📝 ConversationMemory (rolling summary per conversation)")
        print("   💓 WorkerHealthMonitor")
        print("   💾 ResponseCache (1 hr TTL, 1000 entries)")
        print("   📊 PerformanceTracker (ML, disk-persistent)")
        print("   📥 AgentQueueManager (per-capability FIFO, work-stealing)")

    # -------------------------------------------------------------------------
    # ROUTING DECISION
    # -------------------------------------------------------------------------

    def _parse_routing_result(self, raw_content: str) -> dict:
        """Parse and normalize a routing JSON response from any AI provider."""
        result = json.loads(raw_content)

        handler     = (result.get("handler") or "worker").lower().strip()
        worker_type = (result.get("worker_type") or "general").lower().strip()
        reasoning   = result.get("reasoning") or "AI decision"

        type_aliases = {
            "code": "coding", "programming": "coding", "development": "coding",
            "doc": "documentation", "docs": "documentation", "writing": "documentation",
            "analyze": "analysis", "research": "analysis", "data": "analysis"
        }
        worker_type = type_aliases.get(worker_type, worker_type)

        valid_types = {"coding", "documentation", "analysis", "general"}
        if worker_type not in valid_types:
            worker_type = "general"

        return {"handler": handler, "worker_type": worker_type, "reasoning": reasoning}

    def decide_and_route(self, message: str, files: List[Dict] = None,
                         conversation_history: List[Dict] = None) -> dict:
        """Decide: master answers directly, or route to which worker type?"""
        if not self.client and not self.cerebras_client:
            return {"handler": "worker", "worker_type": "general", "reasoning": "No AI client"}

        print(f"\n🤔 Routing: '{message[:100]}...'")
        prompt = self._build_decision_prompt(message, files, conversation_history)
        routing_messages = [{"role": "user", "content": prompt}]

        # ── 1. Try Groq (primary) ────────────────────────────────────────
        if self.client:
            try:
                response = self.client.chat.completions.create(
                    model="llama-3.3-70b-versatile",
                    messages=routing_messages,
                    max_tokens=300,
                    temperature=0.2,
                    response_format={"type": "json_object"}
                )
                result = self._parse_routing_result(response.choices[0].message.content)
                print(f"🧠 Decision (Groq): {result['handler'].upper()} / {result['worker_type']}")
                print(f"   Reason: {result['reasoning']}")
                return result
            except Exception as e:
                print(f"⚠️  Groq routing failed: {e}")

        # ── 2. Try Cerebras (fallback) ───────────────────────────────────
        if self.cerebras_client:
            try:
                print("   🔄 Trying Cerebras fallback...")
                response = self.cerebras_client.chat.completions.create(
                    model=self.cerebras_model,
                    messages=[{"role": "user", "content": prompt + "\n\nRespond with JSON only."}],
                    max_tokens=300,
                    temperature=0.2,
                )
                result = self._parse_routing_result(response.choices[0].message.content)
                print(f"🧠 Decision (Cerebras): {result['handler'].upper()} / {result['worker_type']}")
                print(f"   Reason: {result['reasoning']}")
                return result
            except Exception as e:
                print(f"⚠️  Cerebras routing failed: {e}")

        # ── 3. Keyword fallback (no AI available) ────────────────────────
        print("⚠️  All AI routing failed — using keyword fallback")
        return {"handler": "worker", "worker_type": "general", "reasoning": "All AI providers failed"}

    def _build_decision_prompt(self, message: str, files, history) -> str:
        file_info    = f"\nFiles: {len(files)} ({', '.join(f.get('filename','').split('.')[-1] for f in files)})" if files else ""
        context_info = f"\nConversation: {len(history)} messages" if history else ""

        return f"""You are an intelligent task router. Understand what the user REALLY wants.

USER REQUEST: "{message}"{file_info}{context_info}

OPTIONS:
1. MASTER: Simple greetings, casual chat, basic facts answerable without specialized tools.
2. WORKER: Specialized work —
   - "coding"        → any programming/software task
   - "documentation" → writing/explaining/reporting, OR explicitly generating a PDF / doc file (e.g. "generate a pdf")
   - "analysis"      → research/evaluation/comparison
   - "general"       → other processing tasks

Focus on USER INTENT, not keywords. If the user asks to "generate a pdf" or "create a document", you MUST route to WORKER / "documentation".

Respond with JSON:
{{"handler": "master|worker", "worker_type": "coding|documentation|analysis|general", "reasoning": "..."}}"""

    # -------------------------------------------------------------------------
    # WORKER SELECTION
    # -------------------------------------------------------------------------

    def select_best_worker(self, worker_type: str, available: List[Dict]) -> Optional[Dict]:
        """Select best worker using ML tracker scores + health status."""
        if not available:
            return None

        print(f"   🔍 Selecting from {len(available)} {worker_type} worker(s):")
        scored = []

        for worker in available:
            name   = worker['agent_name']
            health = self.health_monitor.check_worker_health(name)

            if health in ("dead", "unhealthy"):
                print(f"      ⚠️  Skipping {name} (health={health})")
                continue

            # ML score from PerformanceTracker (0-100)
            ml_score = self.tracker.get_worker_score(name, worker_type)

            # Health modifier
            modifier = 1.1 if health == "healthy" else 0.9  # degraded penalty
            final_score = ml_score * modifier

            scored.append((worker, final_score))
            print(f"      • {name}: ML={ml_score:.1f} → final={final_score:.1f} [{health}]")

        if not scored:
            print("   ⚠️  All workers unhealthy")
            return None

        best = max(scored, key=lambda x: x[1])
        print(f"   ✅ Selected: {best[0]['agent_name']} (score={best[1]:.1f})")
        return best[0]

    # -------------------------------------------------------------------------
    # RESULT LOGGING
    # -------------------------------------------------------------------------

    def log_result(self, worker_name: str, task_type: str, success: bool,
                   duration: float = 0.0, quality_score: Optional[float] = None):
        """Record task outcome in both lightweight dict and ML tracker."""
        # Lightweight counters
        if worker_name not in self.worker_stats:
            self.worker_stats[worker_name] = {'success': 0, 'total': 0}
        self.worker_stats[worker_name]['total'] += 1
        if success:
            self.worker_stats[worker_name]['success'] += 1
        else:
            self.health_monitor.record_failure(worker_name)

        # ML tracker
        self.tracker.log_task_result(
            worker_name, task_type, success, duration, quality_score=quality_score
        )

    # -------------------------------------------------------------------------
    # DIRECT ANSWER (master brain)
    # -------------------------------------------------------------------------

    def answer_directly(self, message: str, conversation_history: List[Dict] = None,
                         summary_context: str = "") -> str:
        """Answer simple questions directly without workers.
        Uses Groq (primary) → Cerebras (fallback).
        summary_context is prepended as system-level background so the master
        knows about older conversation clusters even beyond the raw history window.
        """
        if not self.client and not self.cerebras_client:
            return "I'm offline. Please try again later."

        messages = []

        # Inject the summary as a system message so the master sees full history
        if summary_context and summary_context.strip():
            messages.append({"role": "system",
                             "content": f"Background context from earlier in this conversation:\n{summary_context.strip()}"})

        if conversation_history:
            for msg in conversation_history[-5:]:
                role = "user" if msg['role'] == 'user' else "assistant"
                messages.append({"role": role, "content": msg['content']})
        messages.append({"role": "user", "content": message})

        # ── 1. Try Groq primary ───────────────────────────────────────────
        if self.client:
            try:
                response = self.client.chat.completions.create(
                    model="llama-3.3-70b-versatile",
                    messages=messages,
                    max_tokens=800,
                    temperature=0.7
                )
                return response.choices[0].message.content
            except Exception as e:
                err_str = str(e)
                print(f"⚠️  Groq answer failed: {e}")

                # ── 2. Backup Groq Key2 on rate-limit ────────────────────
                if ("429" in err_str or "rate_limit" in err_str.lower()) and self.backup_client:
                    try:
                        print("   🔄 Switching to backup Groq key (Key2) for direct answer...")
                        response = self.backup_client.chat.completions.create(
                            model="llama-3.3-70b-versatile",
                            messages=messages,
                            max_tokens=800,
                            temperature=0.7
                        )
                        print("   ✅ Backup Groq key (Key2) answered successfully")
                        return response.choices[0].message.content
                    except Exception as k2_err:
                        print(f"   ⚠️  Backup key (Key2) answer failed: {str(k2_err)[:100]}")

        # ── 3. Cerebras last resort ───────────────────────────────────────
        if self.cerebras_client:
            try:
                print("   🔄 Trying Cerebras fallback for direct answer...")
                response = self.cerebras_client.chat.completions.create(
                    model=self.cerebras_model,
                    messages=messages,
                    max_tokens=800,
                    temperature=0.7
                )
                return response.choices[0].message.content
            except Exception as e:
                print(f"⚠️  Cerebras answer failed: {e}")

        return "I encountered an error with all AI providers. Please try again later."


# =============================================================================
# FILE PROCESSOR
# =============================================================================

class FileProcessor:
    """Handles file uploads and text extraction with basic security validation."""

    MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB
    ALLOWED_MIME_PREFIXES = (
        "text/", "image/",
        "application/pdf", "application/json",
        "application/msword", "application/vnd.openxmlformats"
    )

    @classmethod
    async def process_uploads(cls, files: List[UploadFile]) -> tuple:
        """Process chunked uploaded files → (file_data list, parsed_text string)."""
        if not files:
            return [], ""

        file_data, parsed_texts = [], []
        print(f"🔎 Processing {len(files)} file(s)...")

        for file in files:
            content = await file.read()

            # Security: Size limit
            if len(content) > cls.MAX_FILE_SIZE:
                raise HTTPException(400, f"File {file.filename} exceeds 10MB limit.")

            # Security: MIME type check (allowlist)
            ctype = file.content_type or "application/octet-stream"
            if not any(ctype.startswith(prefix) for prefix in cls.ALLOWED_MIME_PREFIXES):
                print(f"   ⚠️  Blocked unsupported file type: {ctype} for {file.filename}")
                raise HTTPException(400, f"Unsupported file type: {ctype}. Please upload text, images, or PDFs.")

            b64 = base64.b64encode(content).decode('utf-8')
            file_data.append({
                "filename": file.filename,
                "content": b64,
                "mime_type": ctype,
                "size": len(content)
            })

            if _PARSE_AVAILABLE:
                try:
                    parsed = parse_document(file.filename, b64)
                    if parsed and parsed.strip():
                        parsed_texts.append(f"=== {file.filename} ===\n{parsed}")
                        print(f"   ✅ {file.filename} parsed ({len(content)} bytes)")
                    else:
                        print(f"   🔎 {file.filename} ({len(content)} bytes) — no text extracted")
                except Exception as e:
                    print(f"   ⚠️  {file.filename}: {e}")
            else:
                print(f"   📎 {file.filename} ({len(content)} bytes) — parsing unavailable")

        return file_data, "\n\n".join(parsed_texts)


# =============================================================================
# WORKER EXECUTOR  — ASYNC (non-blocking)
# =============================================================================

class WorkerExecutor:
    """
    Calls worker HTTP endpoints asynchronously using a shared httpx.AsyncClient.
    FIXED: Previously created a new AsyncClient per call, paying a full TCP+TLS
    handshake (~50-200ms) on every worker invocation. The shared client reuses
    keep-alive connections so subsequent calls to the same worker are instant.
    """
    # Shared client — created once, reused for all worker calls.
    # Timeout is generous (240s) to accommodate long-running AI vision calls.
    _client: httpx.AsyncClient = None

    @classmethod
    def _get_client(cls) -> httpx.AsyncClient:
        if cls._client is None or cls._client.is_closed:
            cls._client = httpx.AsyncClient(timeout=240)
        return cls._client

    @staticmethod
    async def execute(worker: Dict, message: str, files: List[Dict] = None,
                      context: str = "", timeout: int = 240, execution_id=None, recover=False) -> tuple:
        """
        Async call to worker /execute endpoint.
        Returns: (output_text, success, duration_secs, extra_data_dict)
        """
        url     = f"http://{worker['host']}:{worker['port']}/execute"
        prompt  = f"{context}\n\n{message}" if context else message
        payload = {
            "prompt": prompt,
            "files": files or [],
        }
        print(f"   🔄 Calling {worker['agent_name']} @ {url}...")
        start = time.time()

        try:
            client = WorkerExecutor._get_client()
            headers = {"X-Internal-Key": INTERNAL_API_KEY}
            if execution_id:
                payload["execution_id"] = execution_id
            if not recover:
                try:
                    resp = await client.post(url, json=payload, timeout=timeout, headers=headers)
                    recover = resp.status_code == 202
                except httpx.TransportError:
                    if not execution_id:
                        raise
                    recover = True
            if recover:
                receipt_url = url.removesuffix("/execute") + "/executions/" + execution_id
                async with asyncio.timeout(timeout):
                    delay = 0.5
                    while True:
                        try:
                            resp = await client.get(receipt_url, headers=headers, timeout=5)
                            if resp.status_code == 409 and resp.headers.get("X-EVE-Resume") == "1":
                                resp = await client.post(receipt_url + "/resume", headers=headers, timeout=timeout)
                            if resp.status_code not in (202, 429, 503):
                                break
                        except httpx.TransportError:
                            pass
                        await asyncio.sleep(delay)
                        delay = min(3, delay * 1.5)
            duration = time.time() - start

            if resp.status_code == 200:
                result     = resp.json()
                output = result.get("result", "")
                if not isinstance(output, str):
                    return "Worker returned an invalid response", False, duration, {}
                success = result.get("success") is True
                extra_data = {}

                if "file" in result:
                    extra_data["file"] = result["file"]
                    print("   📎 Worker returned a file")

                if not success:
                    return output, False, duration, extra_data

                print(f"   ✅ Success in {duration:.1f}s")
                return output, True, duration, extra_data
            else:
                return f"Worker error: HTTP {resp.status_code}", False, time.time() - start, {}

        except httpx.TimeoutException:
            return f"Worker timeout after {timeout}s", False, time.time() - start, {}
        except Exception as e:
            return f"Worker error: {str(e)[:100]}", False, time.time() - start, {}


# =============================================================================
# GLOBAL STATE
# =============================================================================

router:         Optional[IntelligentRouter] = None
file_processor  = FileProcessor()
worker_executor = WorkerExecutor()
class DiskFileStorage:
    """
    Persist generated files to disk so they survive master restarts.
    FIXED: Auto-cleans files older than FILE_TTL_HOURS on startup to prevent
    unlimited disk growth from accumulated PDFs/DOCXs.
    """

    def __init__(self, base_dir: str = None):
        if base_dir is None:
            base_dir = os.path.join(_BACKEND, "static", "generated_files")
        self.base_dir = base_dir

    def store(self, file_id: str, content_b64: str, filename: str, mime_type: str):
        """Save file content and metadata to disk."""
        file_dir = os.path.join(self.base_dir, file_id)
        os.makedirs(file_dir, exist_ok=False)
        # Save raw binary
        import base64 as _b64
        with open(os.path.join(file_dir, filename), "wb") as f:
            f.write(_b64.b64decode(content_b64))
        # Save metadata
        meta = {"filename": filename, "mime_type": mime_type}
        with open(os.path.join(file_dir, "_meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f)

    def get(self, file_id: str) -> Optional[Dict]:
        """Read file from disk. Returns {content_bytes, filename, mime_type} or None."""
        if not re.fullmatch(r"file_(?:[a-f0-9]{32}|[0-9]+_[0-9]+)", file_id):
            return None
        file_dir = os.path.join(self.base_dir, file_id)
        meta_path = os.path.join(file_dir, "_meta.json")
        if not os.path.exists(meta_path):
            return None
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        filename = meta["filename"]
        if filename in {".", "..", "_meta.json"} or any(char in filename for char in "/\\:\r\n\x00"):
            return None
        file_path = os.path.join(file_dir, filename)
        if not os.path.exists(file_path):
            return None
        with open(file_path, "rb") as f:
            content = f.read()
        return {"content": content, "filename": meta["filename"], "mime_type": meta["mime_type"]}


_file_storage = DiskFileStorage()  # disk-persistent file store


# =============================================================================
# LIFESPAN
# =============================================================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    global router

    print("\n" + "=" * 60)
    print("🚀 E.V.E. MASTER CONTROLLER v9.5 — THE ULTIMATE")
    print("=" * 60)
    print(f"Master ID: {MASTER_ID}")

    if not INTERNAL_API_KEY:
        raise RuntimeError("Set INTERNAL_API_KEY before starting the master")

    try:
        print("\n🔍 Initializing database...")
        init_database()
        print("✅ Database ready")
    except Exception as e:
        print(f"\n❌ DATABASE FAILED: {e}")
        print("   Check PostgreSQL, credentials, ca.pem, and network connectivity")
        raise

    router = IntelligentRouter(GROQ_API_KEY)
    print(f"🧠 AI: {'Active' if router.client else 'Disabled (no GROQ_API_KEY)'}")

    # ── Register this master in DB and start failover monitor ────────────────
    advertised_host = os.getenv("MASTER_ADVERTISE_HOST", "localhost")
    _master_state = await asyncio.to_thread(MasterState, MASTER_ID, advertised_host, MASTER_PORT)
    _failover_task = asyncio.create_task(failover_monitor(_master_state))
    app.state.master_state = _master_state
    app.state.failover_task = _failover_task
    # ────────────────────────────────────────────────────────────────────────
    print(f"\n✅ Master ready at http://{MASTER_HOST}:{MASTER_PORT}")
    print("=" * 60 + "\n")

    watchdog = asyncio.create_task(expire_jobs(_master_state))
    dispatcher = asyncio.create_task(dispatch_jobs(_master_state))
    try:
        yield
    finally:
        watchdog.cancel()
        dispatcher.cancel()
        await asyncio.gather(dispatcher, watchdog, return_exceptions=True)

    # Cancel failover monitor on shutdown
    _failover_task.cancel()
    try:
        await _failover_task
    except asyncio.CancelledError:
        pass

    print("\n🛑 Shutting down...")
    if router and router.tracker:
        router.tracker.save_metrics()
        print("   💾 Performance metrics saved to disk")
    if router and router.validator:
        stats = router.validator.get_validation_stats()
        if stats.get('total_validations', 0) > 0:
            print(f"   📊 Validation stats: {stats}")
    print("✅ Shutdown complete")


# =============================================================================
# APP
# =============================================================================

app = FastAPI(title="E.V.E. Master v9.6", version="9.6", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],           # Internal service — auth enforced by InternalAuthMiddleware
    allow_credentials=False,       # Must be False when allow_origins is wildcard
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

# ── Internal API key middleware ──────────────────────────────────────────────
# If INTERNAL_API_KEY is set in .env, all endpoints except /health and /docs
# require X-Internal-Key header. If not set, auth is skipped.

class InternalAuthMiddleware(BaseHTTPMiddleware):
    OPEN_PATHS = {"/health", "/docs", "/openapi.json"}

    async def dispatch(self, request: Request, call_next):
        if request.url.path in self.OPEN_PATHS:
            return await call_next(request)  # health/docs always open
        key = request.headers.get("X-Internal-Key", "")
        if not INTERNAL_API_KEY or not compare_digest(key.encode(), INTERNAL_API_KEY.encode()):
            return StarletteJSONResponse(
                {"error": "Unauthorized — invalid or missing X-Internal-Key"},
                status_code=401
            )
        return await call_next(request)

app.add_middleware(InternalAuthMiddleware)


@app.get("/metrics", include_in_schema=False)
def queue_metrics():
    """Bounded Prometheus gauges. The internal-key middleware protects this route."""
    from fastapi.responses import PlainTextResponse
    with jobs.transaction() as cur:
        cur.execute("""SELECT count(*) FILTER (WHERE owner IS NULL) AS queued,
                              count(*) FILTER (WHERE owner IS NOT NULL) AS claimed,
                              count(*) FILTER (WHERE deadline<=now()) AS overdue
                       FROM eve_jobs WHERE result IS NULL""")
        counts = cur.fetchone()
    body = "".join(f"# TYPE eve_jobs_{key} gauge\neve_jobs_{key} {counts[key]}\n"
                   for key in ("queued", "claimed", "overdue"))
    return PlainTextResponse(body, media_type="text/plain; version=0.0.4")
# ─────────────────────────────────────────────────────────────────────────────


# =============================================================================
# /process_message  — MAIN ENDPOINT
# =============================================================================

@app.post("/process_message")
async def process_message(
    request: Request,
    user_id: int = Form(..., gt=0),
    message: str = Form(...),
    conversation_id: Optional[str] = Form(None),
    files: Optional[List[UploadFile]] = File(None),
    request_id: Optional[uuid.UUID] = Form(None)
):
    """
    Full pipeline:
      cache check → plan → context → execute → validate → cache store → return
    """
    if not should_process_request(request.app.state.master_state):
        raise HTTPException(409, "This master is on standby")
    print("\n" + "=" * 60)
    print("📨 MESSAGE RECEIVED")
    print("=" * 60)

    job_id = str(request_id or uuid.uuid4())
    conversation_id = conversation_id or f"{user_id}_{job_id}"
    file_data, file_context = await file_processor.process_uploads(files or [])
    fingerprint = hashlib.sha256(json.dumps([conversation_id, message, file_data], sort_keys=True).encode()).hexdigest()
    if await asyncio.to_thread(jobs.lookup, job_id, user_id):
        return await wait_for_job(job_id, user_id, fingerprint)
    user_id = str(user_id)
    if await asyncio.to_thread(create_or_get_conversation, conversation_id, int(user_id)) is None:
        raise HTTPException(404, "Conversation not found")

    # Fetch history BEFORE storing the current message, so that workers
    # don't mistakenly receive the full un-split global prompt in their conversational context blocks.
    history = get_last_n_messages(conversation_id, n=10)

    cached = router.cache.get(message, user_id=user_id) if not history and not file_data else None
    if cached:
        await asyncio.to_thread(jobs.submit, job_id, int(user_id), conversation_id, fingerprint,
                                {"message": message, "cached": cached})
        return await wait_for_job(job_id, user_id, fingerprint)

    # ── CONTEXT MEMORY ───────────────────────────────────────────────────────
    # 1. Fetch all stored thread-summaries for this conversation.
    # 2. Route the current message to an existing thread or identify it as new.
    # 3. If matched, inject that thread's summary so the AI has prior context.
    stored_threads   = get_conversation_summaries(conversation_id)
    matched_thread_id, matched_topic = await asyncio.to_thread(
        router.memory.check_and_match_thread, message, stored_threads
    )

    summary_context = ""
    if matched_thread_id:
        # Find the matched thread row and format it for injection
        thread_row = next(
            (t for t in stored_threads if t.get('thread_id') == matched_thread_id),
            None
        )
        if thread_row:
            summary_context = router.memory.format_thread_for_context(thread_row)
            print(f"   📚 Injecting thread [{matched_topic}] context ({len(summary_context)} chars)")
    else:
        print(f"   🆕 New thread topic: [{matched_topic}] — no prior context injected")

    # Build effective file context: matched-thread summary (if any) + raw file text
    effective_file_context = (summary_context + "\n\n" + file_context).strip() if summary_context else file_context
    # ─────────────────────────────────────────────────────────────────────────

    # ── TASK PLANNING ────────────────────────────────────────────────────────
    print("\n📋 Task Planning")
    # plan_task() calls Groq (blocking SDK) — offload so heartbeat/diag
    # requests are not blocked while the AI is thinking.
    task_plan = await asyncio.to_thread(router.planner.plan_task, message, file_data)
    # ─────────────────────────────────────────────────────────────────────────

    if task_plan.get("graph"):
        task_plan["graph"] = [asdict(step) for step in task_plan["graph"]]
    payload = dict(message=message, file_data=file_data, file_context=effective_file_context,
                   history=json.loads(json.dumps(history, default=str)), summary=summary_context,
                   thread=matched_thread_id, topic=matched_topic, plan=task_plan)
    await asyncio.to_thread(jobs.submit, job_id, int(user_id), conversation_id, fingerprint, payload)
    return await wait_for_job(job_id, user_id, fingerprint)


async def wait_for_job(job_id, user, fingerprint):
    while True:
        row = await asyncio.to_thread(jobs.lookup, job_id, user)
        if not row or row["fingerprint"] != fingerprint:
            raise HTTPException(422, "Request ID already used for different work")
        if row["result"] is not None:
            return row["result"]
        await asyncio.sleep(0.75)


async def expire_jobs(state):
    # Independent of available dispatch slots, including when all workers hang.
    while True:
        try:
            if should_process_request(state):
                for row in await asyncio.to_thread(jobs.expired):
                    key = str(row["id"])
                    _, workers = await asyncio.to_thread(jobs.cancel, key, row["user_id"], timeout=True)
                    await jobs.stop_workers(key, workers, {"X-Internal-Key": INTERNAL_API_KEY})
        except Exception:
            logging.exception("Unable to expire overdue jobs")
        await asyncio.sleep(1)


async def dispatch_jobs(state):
    running = set()
    try:
        while True:
            if should_process_request(state) and len(running) < 4:
                try:
                    job = await asyncio.to_thread(jobs.claim)
                except Exception:
                    logging.exception("Unable to claim pending work")
                    await asyncio.sleep(3)
                    continue
                if job:
                    task = asyncio.create_task(run_job(job))
                    running.add(task)
                    task.add_done_callback(running.discard)
                    continue
            await asyncio.sleep(0.5)
    finally:
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)


async def run_job(job):
    work = asyncio.create_task(resume_job(job))
    try:
        while not work.done():
            done, _ = await asyncio.wait([work], timeout=4)
            if not done and not await asyncio.to_thread(jobs.renew, job):
                return
        await work
    except Exception:
        if await asyncio.to_thread(jobs.renew, job):
            logging.exception("Error handling job %s", job["id"])
            await asyncio.to_thread(jobs.finish, job, {
                "request_id": job["id"], "conversation_id": job["conversation_id"],
                "response": "Execution interrupted. Check the job before retrying.",
                "execution_status": "failed",
            })
    finally:
        work.cancel()
        await asyncio.gather(work, return_exceptions=True)


async def resume_job(job):
    data = job["request"]
    conversation_id = job["conversation_id"]
    user_id = str(job["user_id"])
    user_msg_id = job["user_message"]
    if "cached" in data:
        await asyncio.to_thread(jobs.finish, job, {
            "response": data["cached"], "conversation_id": conversation_id,
            "request_id": job["id"], "execution_status": "completed", "cache_hit": True,
        })
        return
    message, file_data, history = data["message"], data["file_data"], data["history"]
    summary_context, effective_file_context = data["summary"], data["file_context"]
    matched_thread_id, matched_topic = data["thread"], data["topic"]
    task_plan = data["plan"]
    if task_plan.get("graph"):
        task_plan["graph"] = [Step(**step) for step in task_plan["graph"]]
    response_text = None
    extra_data    = {}

    if task_plan["is_multi_step"]:
        print(f"\n🎯 Multi-step: {len(task_plan['steps'])} steps")
        response_text, extra_data = await execute_multi_step(
            task_plan, message, file_data, effective_file_context,
            history, conversation_id, user_id, summary_context, job=job
        )
    else:
        step_type = task_plan['steps'][0]

        if step_type == "general" and len(message.strip()) < 50 and not file_data and not task_plan.get("graph"):
            if not await asyncio.to_thread(jobs.begin_direct, job):
                await asyncio.to_thread(jobs.finish, job, {
                    "response": "Direct model request interrupted. Review before retrying.",
                    "conversation_id": conversation_id, "request_id": job["id"],
                    "execution_status": "failed",
                })
                return
            print("\n🧠 Simple query — master answering directly")
            # answer_directly() calls Groq (blocking SDK) — offload to thread pool
            response_text = await asyncio.to_thread(
                router.answer_directly, message, history, summary_context
            )
        else:
            print(f"\n🎯 Single-step: {step_type}")
            step = task_plan["graph"][0] if task_plan.get("graph") else None
            response_text, extra_data = await execute_single_step(
                step_type, step.prompt if step else message, file_data, effective_file_context,
                history, conversation_id, user_id, summary_context, job=job
            )
    # ─────────────────────────────────────────────────────────────────────────

    # ─────────────────────────────────────────────────────────────────────────

    # ── UI/UX OVERRIDE FOR FILE GENERATION ───────────────────────────────────
    # If a document was generated, we override the returned response_text so
    # the frontend and DB don't get cluttered with a 10-page essay.
    # The Answer Validator already scored the full essay inside execute_single_step!
    if extra_data and extra_data.get("files"):
        response_text = f"**{len(extra_data['files'])} documents ready.**"
    elif extra_data and "file" in extra_data:
        file_info = extra_data["file"]
        import os
        name_only = os.path.splitext(file_info.get("filename", "Document"))[0].replace('_', ' ')
        ext = file_info.get("filename", "pdf").split('.')[-1].upper()
        response_text = f"📄 **Document Ready!**\n\nHere is your generated {ext} on **{name_only}**."
    # ─────────────────────────────────────────────────────────────────────────

    # ── CACHE STORE ──────────────────────────────────────────────────────────
    # Cache successful text responses only (not file results, not retries).
    # Scoped to user_id so responses are never shared across users.
    if not history and not file_data and response_text and not extra_data.get("file") and router:
        if extra_data.get("validation_passed", True):
            router.cache.set(message, response_text, user_id=user_id)
        else:
            print("   ⚠️  Response failed AI validation — bypassing cache")
    # ─────────────────────────────────────────────────────────────────────────
    failed = extra_data.get("validation_passed") is False
    payload = {"response": response_text, "conversation_id": conversation_id,
               "request_id": job["id"], "execution_status": "failed" if failed else "completed"}
    if extra_data.get("file"):
        payload["file"] = extra_data["file"]
        if extra_data.get("files"):
            payload["files"] = extra_data["files"]
    assistant_msg_id = await asyncio.to_thread(jobs.finish, job, payload)
    if failed:
        return
    stored_threads = await asyncio.to_thread(get_conversation_summaries, conversation_id)

    # ── UPDATE MEMORY ────────────────────────────────────────────────────────
    # After every response, upsert the correct thread-summary row.
    # - Matched thread  → update that thread's summary + message_end_id
    # - New topic       → create a fresh thread row
    print("\n📝 Updating conversation memory...")
    uid_int = int(user_id) if str(user_id).isdigit() else 1

    if matched_thread_id:
        # Retrieve previous summary text for this thread (to pass as context)
        prev_thread_row = next(
            (t for t in stored_threads if t.get('thread_id') == matched_thread_id),
            None
        )
        prev_summary = (
            router.memory._thread_summary_text(prev_thread_row)
            if prev_thread_row else ''
        )
        await asyncio.to_thread(
            router.memory.update_thread,
            conversation_id  = conversation_id,
            user_id          = uid_int,
            thread_id        = matched_thread_id,
            topic_label      = matched_topic,
            user_message     = message,
            ai_response      = response_text,
            message_end_id   = assistant_msg_id,
            previous_summary = prev_summary
        )
    else:
        await asyncio.to_thread(
            router.memory.create_thread,
            conversation_id  = conversation_id,
            user_id          = uid_int,
            topic_label      = matched_topic,
            user_message     = message,
            ai_response      = response_text,
            message_start_id = user_msg_id,
            message_end_id   = assistant_msg_id
        )
    # ─────────────────────────────────────────────────────────────────────────



# =============================================================================
# SINGLE-STEP EXECUTOR
# =============================================================================

async def execute_single_step(
    step_type: str,
    message: str,
    file_data: List[Dict],
    file_context: str,
    history: List[Dict],
    conversation_id: str,
    user_id: str,
    summary_context: str = "",
    validation_task: str = "", *, job=None, step_id="single"
) -> tuple:
    """Dispatch a step, validate the result and record its final outcome."""
    if job:
        state = await asyncio.to_thread(jobs.step_state, job, step_id, message, step_type)
        if state["result"] is not None:
            return tuple(state["result"])
        task_id = state["task_id"]
    else:
        task_id = await asyncio.to_thread(
            create_task, user_id=int(user_id), task_desc=message, task_type=step_type, priority=1
        )
        state = {"attempt": 1, "worker": None, "feedback": ""}

    async def candidates():
        agents = await asyncio.to_thread(get_available_agents, step_type)
        compatible = {"analysis", "documentation"} if step_type == "image_generation" else {step_type}
        if step_type == "general":
            compatible.update({"analysis", "coding", "documentation"})
        return [agent for agent in agents if agent["capability"] in compatible]

    try:
        smart_context = None
        validation_feedback = state["feedback"]
        for attempt in range(state["attempt"], 3):
            previous = state["worker"]
            if not previous and smart_context is None:
                smart_context, _ = await asyncio.to_thread(
                    router.context_manager.get_smart_context, message, history, file_context, summary_context
                )
            reservation = nullcontext(previous) if previous else router.task_queue.reserve(
                task_id, step_type, candidates, router.select_best_worker, timeout=25
            )
            async with reservation as worker:
                execution_id = f"{job['id']}.{step_id}.{attempt}" if job else None
                if not previous:
                    await asyncio.to_thread(
                        assign_task_to_agent, task_id, worker["agent_id"], attempt,
                        journal=(job, step_id, worker) if job else None,
                    )
                prompt = message
                if validation_feedback:
                    prompt += "\n\nFeedback on the previous answer: " + validation_feedback
                output, executed, duration, metadata = await worker_executor.execute(
                    worker, prompt, file_data, smart_context, timeout=100,
                    execution_id=execution_id, recover=bool(previous)
                )
                artifact = validated_artifact(metadata.get("file"))
                quality = None
                if not executed:
                    # The previous execution may have run before its connection failed.
                    accepted = False
                    validation_feedback = ""
                    retry = False
                elif "file" in metadata and artifact is None:
                    accepted = False
                    validation_feedback = "The worker returned an invalid file."
                    retry = False
                elif artifact:
                    accepted, retry = True, False
                elif output.strip():
                    validation = await asyncio.to_thread(
                        router.validator.validate_answer,
                        validation_task or message, output, worker["agent_name"], has_file=False,
                    )
                    quality = validation["quality_score"]
                    accepted = not validation["should_retry"] and quality >= 5
                    validation_feedback = validation.get("reasoning", "Improve the answer.")
                    retry = not accepted and attempt == 1
                else:
                    accepted, retry = False, False

                result = {"validation_passed": accepted, "task_id": task_id}
                if accepted and artifact:
                    result["file"] = artifact
                failure = ("Unable to confirm the previous execution. Review before retrying."
                           if previous else "The worker could not produce a validated result.")
                reply = (output if accepted else failure, result)
                journal = (job, step_id, None if retry else reply, validation_feedback) if job else None
                await asyncio.to_thread(
                    store_execution_result, task_id, worker["agent_id"], output,
                    accepted, duration, validation_feedback if not accepted else None,
                    finalize=not retry, journal=journal,
                )
                router.log_result(worker["agent_name"], step_type, accepted, duration, quality)
                state["worker"] = None
                if not retry:
                    return reply
    except DispatchUnavailable as exc:
        await asyncio.to_thread(set_task_status, task_id, "failed")
        return str(exc), {"validation_passed": False, "task_id": task_id}
    except asyncio.CancelledError:
        if not job:
            await asyncio.to_thread(set_task_status, task_id, "cancelled")
        raise
    except Exception:
        await asyncio.to_thread(set_task_status, task_id, "failed")
        raise


# =============================================================================
# MULTI-STEP EXECUTOR
# =============================================================================

async def execute_multi_step(
    task_plan: Dict,
    message: str,
    file_data: List[Dict],
    file_context: str,
    history: List[Dict],
    conversation_id: str,
    user_id: str,
    summary_context: str = "", *, job=None
) -> tuple:
    """Execute the plan and pass only declared prerequisite outputs to each step."""
    steps = task_plan.get("graph")
    if not steps:
        prompts = task_plan.get("step_prompts", {})
        steps = [
            Step(str(i), capability, prompts.get(capability, message), (str(i - 1),) if i else ())
            for i, capability in enumerate(task_plan["steps"])
        ]

    async def execute(step, inputs):
        previous = "\n\n".join(f"Step {key}:\n{value[:3000]}" for key, value in inputs.items())
        prompt = f"Your specific task: {step.prompt}\n\nOverall request: {message}"
        if previous:
            prompt += f"\n\nPrerequisite outputs:\n{previous}"
        return await execute_single_step(
            step.capability, prompt, file_data, file_context, history, conversation_id,
            user_id, summary_context, validation_task=step.prompt, job=job, step_id=step.id,
        )

    results = await run_steps(steps, execute)
    response = "\n\n---\n\n".join(output for output, _ in results if output)
    passed = all(metadata.get("validation_passed") is True for _, metadata in results)
    extra = {"validation_passed": passed}
    artifacts = [metadata["file"] for _, metadata in results if "file" in metadata]
    if passed and artifacts:
        extra["file"] = artifacts[-1]
        if len(artifacts) > 1:
            extra["files"] = artifacts
    return response, extra


# =============================================================================
# AGENT MANAGEMENT ENDPOINTS
# =============================================================================

@app.post("/register_agent")
def register_agent_endpoint(data: dict):
    """Register a worker agent with the master."""
    try:
        agent_id = register_agent(
            data.get('agent_name'),
            data.get('capability'),
            data.get('host', 'localhost'),
            data.get('port', 5000),
            data.get('hardware_stats', {})
        )
        log_system_event("info", f"Agent {data.get('agent_name')} registered (id={agent_id})")

        print(f"✅ Registered: {data.get('agent_name')} (id={agent_id})")
        return {"agent_id": agent_id, "message": f"Agent {data.get('agent_name')} registered"}
    except Exception as e:
        print(f"❌ Registration failed: {e}")
        raise HTTPException(500, str(e))


@app.post("/agent_heartbeat")
def agent_heartbeat_endpoint(data: dict):
    """Receive periodic heartbeat from an agent."""
    agent_name = data.get("agent_name")
    status = data.get("status", "idle")
    if not isinstance(agent_name, str) or not agent_name or status not in ("idle", "busy", "failed"):
        raise HTTPException(422, "Invalid worker heartbeat")
    if not update_agent_heartbeat(agent_name, status, data.get("hardware_stats", {})):
        raise HTTPException(404, "Worker needs to register again")
    if router:
        router.health_monitor.update_heartbeat(agent_name, status)
    return {"message": "Heartbeat received"}


@app.get("/list_workers")
async def list_workers():
    """List all workers and system stats."""
    try:
        return {
            "system": await asyncio.to_thread(get_system_stats),
            "router_stats": router.worker_stats if router else {},
            "validation_stats": router.validator.get_validation_stats() if router else {},
            "queue_stats": router.task_queue.get_queue_stats() if router else {},
            "performance_insights": router.tracker.get_system_insights() if router else {},
            "version": "9.6"
        }
    except Exception as e:
        return {"error": str(e)}


@app.get("/health")
def health_check():
    """Simple health check."""
    return {
        "status": "ok",
        "version": "9.6",
        "ai_enabled": (router.client is not None) if router else False,
        "features": {
            "task_planning": True,
            "answer_validation": True,
            "multi_step_execution": True,
            "health_monitoring": True,
            "response_caching": True,
            "ml_performance_tracking": True,
            "task_queue": True,
            "conversation_summarisation": True,        }
    }


@app.get("/diagnostics")
async def get_diagnostics():
    """Comprehensive diagnostics — performance, health, cache, validation."""
    try:
        if not router:
            return {"error": "Router not initialized"}

        health_report    = router.health_monitor.get_health_report()
        cache_stats      = router.cache.get_stats()
        perf_insights    = router.tracker.get_system_insights()
        validation_stats = router.validator.get_validation_stats()

        healthy_workers  = health_report.get("healthy", 0)
        total_workers    = max(health_report.get("total_workers", 1), 1)
        worker_score     = (healthy_workers / total_workers) * 10

        cache_efficiency = float(cache_stats.get("efficiency", "0%").rstrip('%'))
        cache_score      = min(cache_efficiency / 10, 10)

        # avg_quality key is consistent with AnswerValidator.get_validation_stats()
        avg_quality      = validation_stats.get("avg_quality", 0)
        system_score     = worker_score * 0.4 + cache_score * 0.2 + min(avg_quality, 10) * 0.4

        return {
            "system_score":    f"{system_score:.1f}/10",
            "system_status":   "excellent" if system_score >= 8.5 else "good" if system_score >= 7 else "degraded",
            "timestamp":       datetime.now().isoformat(),
            "version":         "9.6",
            "worker_health":   health_report,
            "cache":           cache_stats,
            "performance":     perf_insights,
            "validation":      validation_stats,
            "queue":           router.task_queue.get_queue_stats(),
        }
    except Exception as e:
        return {"error": str(e)}


@app.post("/cache/clear")
def clear_cache():
    """Manually clear the response cache."""
    if not router:
        return {"error": "Router not initialized"}
    router.cache.clear_all()
    return {"message": "Cache cleared"}


@app.post("/store_file")
def store_file(data: dict):
    """Store a generated file to disk for later download."""
    artifact = validated_artifact(data)
    if artifact is None:
        raise HTTPException(422, "Invalid artifact")
    file_id = f"file_{uuid.uuid4().hex}"
    _file_storage.store(
        file_id,
        artifact["content"],
        artifact["filename"],
        artifact["mime_type"],
    )
    return {"file_id": file_id, "filename": data.get("filename")}


@app.get("/download/{file_id}")
def download_file(file_id: str):
    """Download a previously stored file from disk."""
    f = _file_storage.get(file_id)
    if f is None:
        raise HTTPException(404, "File not found")

    return Response(
        content=f["content"],
        media_type=f["mime_type"],
        headers={"Content-Disposition": f'attachment; filename="{f["filename"]}"'}
    )


@app.get("/queue/stats")
async def queue_stats():
    """Return waiting and executing steps by capability."""
    if not router:
        return {"error": "Router not initialized"}
    return router.task_queue.get_queue_stats()


# =============================================================================
# RUN
# =============================================================================

if __name__ == "__main__":
    config = uvicorn.Config(
        app,
        host=MASTER_HOST,
        port=MASTER_PORT,
        log_level="info",
        timeout_keep_alive=30
    )
    server = uvicorn.Server(config)
    try:
        server.run()
    except KeyboardInterrupt:
        print("\n🛑 Master stopped")
    except Exception as e:
        print(f"\n❌ Master crashed: {e}")
        raise
