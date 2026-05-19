"""
E.V.E. Worker Base - NEW VERSION with Hardware Monitoring & Auto-Registration
- Auto-registers in AI_Agents table
- Sends hardware metrics in heartbeat
- Supports file processing
- dashboard_log() forwards logs to master terminal over the network

FIX 1: .env loaded from backend root explicitly (not find_dotenv which can
        pick up the wrong file when running from the workers/ subfolder).
FIX 2: WORKER_HOST read from .env — socket.gethostname() on Windows returns
        unpredictable PC names, not the mDNS .local name other laptops need.
FIX 3: dashboard_log() + _process_dashboard_logs() added so all worker logs
        are forwarded to the master's /remote_log endpoint and appear in the
        master's documentation/coding terminal UI.
"""

import os
import sys
import queue

# ── Load .env from backend root BEFORE anything else ─────────────────────────
# Workers live in backend/workers/ so we go one level up to find backend/.env
_WORKERS_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.abspath(os.path.join(_WORKERS_DIR, ".."))
_ENV_FILE    = os.path.join(_BACKEND_DIR, ".env")

from dotenv import load_dotenv
loaded = load_dotenv(_ENV_FILE, override=True)
print(f"📋 .env loaded from: {_ENV_FILE}  (found={loaded})")
print(f"   MASTER_HOST = {os.getenv('MASTER_HOST', 'NOT SET')}")
print(f"   WORKER_HOST = {os.getenv('WORKER_HOST', 'NOT SET')}")
# ─────────────────────────────────────────────────────────────────────────────

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

import time
import requests
import psutil
from fastapi import FastAPI
from pydantic import BaseModel
from typing import Optional, List, Dict
from threading import Thread


class BaseWorker:
    def __init__(self, worker_id, specialization, port):
        self.worker_id       = worker_id
        self.specialization  = specialization
        self.port            = port
        self.master_host     = os.getenv("MASTER_HOST", "parvathy.local")
        self.master_port     = os.getenv("MASTER_PORT", "8001")
        self.master_url      = f"http://{self.master_host}:{self.master_port}"
        self.is_running      = False
        self.agent_id        = None
        self._current_status = "idle"

        self._internal_key     = os.getenv("INTERNAL_API_KEY", "")
        self._internal_headers = {"X-Internal-Key": self._internal_key} if self._internal_key else {}

        # WORKER_HOST must be set in .env — fallback warns loudly
        self.worker_host = os.getenv("WORKER_HOST", "").strip()
        if not self.worker_host:
            import socket
            fallback = socket.gethostname() + ".local"
            print(f"\n{'⚠️ ' * 10}")
            print(f"WARNING: WORKER_HOST not set in {_ENV_FILE}")
            print(f"Falling back to: {fallback}  (may not be reachable!)")
            print(f"Add this line to backend/.env:")
            print(f"   WORKER_HOST=Niyati.local")
            print(f"{'⚠️ ' * 10}\n")
            self.worker_host = fallback

        # ── Safe queue-based dashboard logging ───────────────────────────────
        # Runs in a background thread so it never blocks the worker.
        self._log_queue = queue.Queue()
        log_thread = Thread(target=self._process_dashboard_logs, daemon=True)
        log_thread.start()
        # ─────────────────────────────────────────────────────────────────────

        self.app = FastAPI(title=f"E.V.E. Worker - {worker_id}")
        self.register_routes()

    # ─────────────────────────────────────────────────────────────────────────

    def get_hardware_stats(self) -> Dict:
        try:
            return {
                "cpu":    round(psutil.cpu_percent(interval=0.1), 2),
                "memory": round(psutil.virtual_memory().percent, 2)
            }
        except Exception as e:
            print(f"⚠️  Hardware stats error: {e}")
            return {"cpu": 0.0, "memory": 0.0}

    # ─────────────────────────────────────────────────────────────────────────

    def dashboard_log(self, message: str):
        """Print locally AND forward to master dashboard terminal via queue."""
        print(message)
        msg = str(message).strip()
        # Skip empty lines and uvicorn access-log noise
        if msg and not msg.startswith("INFO:"):
            self._log_queue.put(msg)

    def _process_dashboard_logs(self):
        """Background thread: drains the log queue and POSTs batches to master."""
        while True:
            try:
                # Block until at least one message arrives
                lines = [self._log_queue.get(timeout=1)]

                # Drain anything else that arrived at the same time
                while not self._log_queue.empty():
                    lines.append(self._log_queue.get_nowait())

                if lines:
                    requests.post(
                        f"{self.master_url}/remote_log",
                        json={"worker_id": self.worker_id, "lines": lines},
                        headers=self._internal_headers,
                        timeout=2
                    )
            except queue.Empty:
                pass  # Nothing in queue — loop and wait again
            except Exception:
                pass  # Silent fail: master may be temporarily unreachable

    # ─────────────────────────────────────────────────────────────────────────

    def register_routes(self):
        class TaskRequest(BaseModel):
            prompt:    str
            timestamp: Optional[str]        = None
            files:     Optional[List[Dict]] = None

        @self.app.post("/execute")
        async def execute_endpoint(request: TaskRequest):
            self._current_status = "busy"
            try:
                if hasattr(self, 'execute_task'):
                    import inspect
                    if 'files' in inspect.signature(self.execute_task).parameters:
                        return await self.execute_task(request.prompt, files=request.files)
                    else:
                        return await self.execute_task(request.prompt)
                return {"result": "execute_task not implemented", "success": False}
            finally:
                self._current_status = "idle"

        @self.app.get("/health")
        async def health_endpoint():
            return await self.health_check()

    # ─────────────────────────────────────────────────────────────────────────

    def register_with_master(self, max_retries=5, initial_delay=2):
        print(f"\n🔌 Registering {self.worker_id} with master...")
        print(f"   Master URL  : {self.master_url}")
        print(f"   Worker host : {self.worker_host}:{self.port}")
        print(f"   Capability  : {self.specialization}")

        for attempt in range(1, max_retries + 1):
            try:
                hw = self.get_hardware_stats()
                r  = requests.post(
                    f"{self.master_url}/register_agent",
                    json={
                        "agent_name":     self.worker_id,
                        "capability":     self.specialization,
                        "host":           self.worker_host,
                        "port":           self.port,
                        "hardware_stats": hw
                    },
                    headers=self._internal_headers,
                    timeout=30
                )
                if r.status_code == 200:
                    self.agent_id = r.json().get('agent_id')
                    print(f"✅ Registered! Agent ID: {self.agent_id}")
                    print(f"   Master calls back at: http://{self.worker_host}:{self.port}")
                    return True
                print(f"⚠️ Attempt {attempt}/{max_retries}: HTTP {r.status_code}")

            except requests.exceptions.ConnectionError:
                print(f"⚠️ Attempt {attempt}/{max_retries}: Cannot reach {self.master_url}")
                print(f"   → Same Wi-Fi? Master running on port 8001?")
            except requests.exceptions.Timeout:
                print(f"⚠️ Attempt {attempt}/{max_retries}: Timed out")
            except Exception as e:
                print(f"⚠️ Attempt {attempt}/{max_retries}: {e}")

            if attempt < max_retries:
                delay = initial_delay * (2 ** (attempt - 1))
                print(f"   Retrying in {delay}s...")
                time.sleep(delay)

        print(f"❌ Registration failed after {max_retries} attempts")
        return False

    # ─────────────────────────────────────────────────────────────────────────

    def send_heartbeat(self):
        while self.is_running:
            if self.agent_id is None:
                if self.register_with_master(max_retries=1, initial_delay=0):
                    print(f"✅ Late registration succeeded! Agent ID: {self.agent_id}")
            try:
                hw = self.get_hardware_stats()
                r  = requests.post(
                    f"{self.master_url}/agent_heartbeat",
                    json={
                        "agent_name":     self.worker_id,
                        "status":         self._current_status,
                        "hardware_stats": hw
                    },
                    headers=self._internal_headers,
                    timeout=30
                )
                if r.status_code == 200:
                    print(f"💓 Heartbeat | CPU: {hw['cpu']}% | RAM: {hw['memory']}% | {self._current_status}")
                else:
                    print(f"⚠️  Heartbeat: HTTP {r.status_code}")
            except requests.exceptions.ConnectionError:
                print(f"⚠️  Heartbeat: master unreachable at {self.master_url}")
            except Exception as e:
                print(f"⚠️  Heartbeat error: {e}")
            time.sleep(5)

    # ─────────────────────────────────────────────────────────────────────────

    async def execute_task(self, prompt: str, files: list = None):
        raise NotImplementedError("Subclass must implement execute_task")

    async def health_check(self):
        hw = self.get_hardware_stats()
        return {
            "status":         "healthy",
            "worker_id":      self.worker_id,
            "agent_id":       self.agent_id,
            "specialization": self.specialization,
            "worker_host":    self.worker_host,
            "master_url":     self.master_url,
            "file_support":   True,
            "hardware":       hw
        }

    def start(self):
        import uvicorn

        print(f"\n{'='*60}")
        print(f"🤖 Starting {self.worker_id}")
        print(f"{'='*60}")
        print(f"Specialization : {self.specialization}")
        print(f"Port           : {self.port}")
        print(f"Worker host    : {self.worker_host}")
        print(f"Master URL     : {self.master_url}")
        print(f"{'='*60}\n")

        self.register_with_master()

        self.is_running = True
        Thread(target=self.send_heartbeat, daemon=True).start()

        print(f"\n✅ {self.worker_id} running on port {self.port}")
        print(f"💓 Heartbeats every 15s\n")

        uvicorn.run(self.app, host="0.0.0.0", port=self.port, log_level="info")