"""
E.V.E. Worker Base - NEW VERSION with Hardware Monitoring & Auto-Registration
- Auto-registers in AI_Agents table
- Sends hardware metrics in heartbeat
- Supports file processing
"""

import os
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))
import asyncio
import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
import time
import socket
import requests
import psutil
from fastapi import FastAPI, Header, HTTPException
from secrets import compare_digest
from pydantic import BaseModel
from typing import Optional, List, Dict
from threading import Thread
if __package__:
    from .receipts import Receipts
else:
    from receipts import Receipts




class BaseWorker:
    def __init__(self, worker_id, specialization, port):
        self.worker_id = worker_id
        self.specialization = specialization
        self.port = port
        self.worker_host = os.getenv("WORKER_HOST", "").strip() or socket.gethostname() + ".local"
        self.master_host = os.getenv("MASTER_HOST", "localhost")
        self.master_port = os.getenv("MASTER_PORT", "8001")
        if str(self.master_port) in ["8001", "8000"]:
            self.master_url = f"http://{self.master_host}:{self.master_port}"
        else:
            self.master_url = f"http://{self.master_host}:{self.master_port}/system"
        self.master_url = os.getenv("EVE_MASTER_URL", self.master_url).rstrip("/")
        self.is_running = False
        self.agent_id = None  # Will be set after registration
        self._current_status = "idle"  # tracks busy/idle for heartbeats
        self._execution_lock = asyncio.Lock()
        self._receipts = Receipts(worker_id)
        self._active_execution = None
        self._active_task = None

        # Internal auth key for master communication
        self._internal_key = os.getenv("INTERNAL_API_KEY", "")
        self._internal_headers = {"X-Internal-Key": self._internal_key} if self._internal_key else {}

        # Create FastAPI app
        self.app = FastAPI(title=f"E.V.E. Worker - {worker_id}")

        # Explicit dashboard logger queue
        import queue
        self._log_queue = queue.Queue()
        Thread(target=self._process_dashboard_logs, daemon=True).start()

        # Register routes
        self.register_routes()

    def dashboard_log(self, message: str):
        """Prints locally AND forwards explicitly to the master dashboard UI."""
        print(message)
        if message and str(message).strip() and not str(message).strip().startswith("INFO:"):
            self._log_queue.put(str(message))

    def _process_dashboard_logs(self):
        """Background thread that drains log queue and posts to master"""
        import queue
        while True:
            try:
                # Wait for at least one log, block for up to 1 second
                lines = [self._log_queue.get(timeout=1)]
                # Drain whatever else is in the queue immediately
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
                pass
            except Exception:
                pass # Silent fail if master is unreachable


    def get_hardware_stats(self) -> Dict:
        """Get current hardware statistics using psutil"""
        try:
            # CPU usage (percentage)
            cpu_percent = psutil.cpu_percent(interval=0.1)

            # Memory usage (percentage)
            memory = psutil.virtual_memory()
            memory_percent = memory.percent


            return {
                "cpu": round(cpu_percent, 2),
                "memory": round(memory_percent, 2)
            }
        except Exception as e:
            print(f"⚠️  Hardware stats error: {e}")
            return {"cpu": 0.0, "memory": 0.0}

    def register_routes(self):
        """Register FastAPI routes with FILE SUPPORT"""

        class TaskRequest(BaseModel):
            prompt: str
            timestamp: Optional[str] = None
            files: Optional[List[Dict]] = None  # File support
            execution_id: Optional[str] = None

        def authorize(key):
            if not self._internal_key or not compare_digest(key.encode(), self._internal_key.encode()):
                raise HTTPException(status_code=401, detail="Invalid worker credentials")

        @self.app.get("/executions/{execution_id}")
        async def execution_result(execution_id: str, x_internal_key: str = Header(default="")):
            authorize(x_internal_key)
            if execution_id == self._active_execution:
                raise HTTPException(202, "Still running")
            state, result = await asyncio.to_thread(self._receipts.read, execution_id)
            if state == "missing":
                raise HTTPException(404, "Unknown execution")
            if state == "checkpoint":
                raise HTTPException(409, "Checkpoint available", headers={"X-EVE-Resume": "1"})
            if state != "finished":
                raise HTTPException(409, "Outcome uncertain. Manual review required")
            return result

        @self.app.post("/executions/{execution_id}/cancel")
        async def cancel(execution_id: str, x_internal_key: str = Header(default="")):
            authorize(x_internal_key)
            if self._active_execution == execution_id and self._active_task:
                self._active_task.cancel()
            await asyncio.to_thread(self._receipts.cancel, execution_id)
            # Dispatch may have started while the cancellation was being journaled.
            if self._active_execution == execution_id and self._active_task:
                self._active_task.cancel()
            return {"execution_id": execution_id, "status": "cancelled",
                    "idle": self._active_execution is None and self._current_status == "idle"}

        @self.app.post("/executions/{execution_id}/resume")
        async def resume(execution_id: str, x_internal_key: str = Header(default="")):
            authorize(x_internal_key)
            if self._execution_lock.locked():
                raise HTTPException(429, "Worker is at capacity")
            async with self._execution_lock:
                state, checkpoint = await asyncio.to_thread(self._receipts.read, execution_id)
                if state != "checkpoint":
                    return await execution_result(execution_id, x_internal_key)
                self._active_execution = execution_id
                self._active_task = asyncio.current_task()
                self._current_status = "busy"
                try:
                    result = await self.continue_checkpoint(checkpoint)
                    await asyncio.to_thread(self._receipts.transition, execution_id,
                                            "started", "finished", result)
                    return result
                except asyncio.CancelledError:
                    raise HTTPException(409, "Execution stopped")
                finally:
                    self._active_task = None
                    self._active_execution = None
                    self._current_status = "idle"

        @self.app.post("/execute")
        async def execute_endpoint(request: TaskRequest, x_internal_key: str = Header(default="")):
            authorize(x_internal_key)
            key = request.execution_id
            if key and key == self._active_execution:
                raise HTTPException(202, "Still running")
            if self._execution_lock.locked():
                raise HTTPException(429, "Worker is at capacity")
            async with self._execution_lock:
                if not key:
                    return await self._execute_request(request.prompt, request.files)
                action = await asyncio.to_thread(self._receipts.start, key, request.prompt, request.files)
                if action == "conflict":
                    raise HTTPException(409, "Execution ID reused with different inputs")
                if action == "existing":
                    return await execution_result(key, x_internal_key)
                self._active_execution = key
                self._active_task = asyncio.current_task()
                try:
                    result = await self._execute_request(request.prompt, request.files)
                    await asyncio.to_thread(self._receipts.transition, key, "started", "finished", result)
                    return result
                except asyncio.CancelledError:
                    raise HTTPException(409, "Execution stopped")
                finally:
                    self._active_task = None
                    self._active_execution = None

        @self.app.get("/health")
        async def health_endpoint():
            return await self.health_check()

    async def save_checkpoint(self, data):
        if self._active_execution:
            await asyncio.to_thread(self._receipts.transition, self._active_execution,
                                    "started", "checkpoint", data)

    async def continue_checkpoint(self, data):
        # Claim the next stage before doing work, even on the original process.
        if self._active_execution:
            await asyncio.to_thread(self._receipts.transition, self._active_execution,
                                    "checkpoint", "started")
        return await self.resume_task(data)

    async def resume_task(self, data):
        raise NotImplementedError("No resumable stage for this worker")

    async def _execute_request(self, prompt, files):
        import inspect

        self._current_status = "busy"
        try:
            if "files" in inspect.signature(self.execute_task).parameters:
                return await self.execute_task(prompt, files=files)
            return await self.execute_task(prompt)
        finally:
            self._current_status = "idle"

    def register_with_master(self, max_retries=5, initial_delay=2):
        """Register this worker with master with retry logic - STORES IN AI_AGENTS TABLE"""
        print(f"🔌 Registering {self.worker_id} with master...")
        print(f"   Master: {self.master_url}")
        print(f"   Specialization: {self.specialization}")

        for attempt in range(1, max_retries + 1):
            try:
                # Use WORKER_HOST env var so the master knows where to reach this worker
                # Falls back to auto-detected hostname if not set
                my_host = self.worker_host

                # Get hardware stats for registration
                hw_stats = self.get_hardware_stats()

                response = requests.post(
                    f"{self.master_url}/register_agent",
                    json={
                        "agent_name": self.worker_id,
                        "capability": self.specialization,
                        "host": my_host,
                        "port": self.port,
                        "hardware_stats": hw_stats
                    },
                    headers=self._internal_headers,
                    timeout=5
                )

                if response.status_code == 200:
                    data = response.json()
                    self.agent_id = data.get('agent_id')
                    print(f"✅ Registered successfully! Agent ID: {self.agent_id}")
                    print(f"   CPU: {hw_stats['cpu']}% | RAM: {hw_stats['memory']}%")
                    return True
                else:
                    print(f"⚠️ Registration attempt {attempt}/{max_retries} failed: HTTP {response.status_code}")

            except requests.exceptions.Timeout:
                print(f"⚠️ Registration attempt {attempt}/{max_retries} timed out")
            except Exception as e:
                print(f"⚠️ Registration attempt {attempt}/{max_retries} failed: {e}")

            # Wait before retry with exponential backoff
            if attempt < max_retries:
                delay = initial_delay * (2 ** (attempt - 1))  # 2, 4, 8, 16 seconds
                print(f"   Retrying in {delay} seconds...")
                time.sleep(delay)

        print(f"❌ Failed to register after {max_retries} attempts")
        return False

    def _get_lan_ip(self) -> str:
        """Auto-detect this machine's current LAN IP."""
        import socket
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127."):
                    return ip
        except Exception:
            pass
        return "127.0.0.1"

    def send_heartbeat(self):
        """Send heartbeat with hardware metrics every 3 seconds.
        Also retries registration if it hasn't succeeded yet."""
        while self.is_running:
            # If not yet registered, retry registration first
            if self.agent_id is None:
                if self.register_with_master(max_retries=1, initial_delay=0):
                    print(f"✅ Late registration succeeded! Agent ID: {self.agent_id}")

            try:
                hw_stats = self.get_hardware_stats()

                response = requests.post(
                    f"{self.master_url}/agent_heartbeat",
                    json={
                        "agent_name": self.worker_id,
                        "status": self._current_status,
                        "hardware_stats": hw_stats,
                        "host": self.worker_host,
                        "port": self.port
                    },
                    headers=self._internal_headers,
                    timeout=30
                )

                if response.status_code == 200:
                    print(f"💓 Heartbeat | CPU: {hw_stats['cpu']}% | RAM: {hw_stats['memory']}% | Status: {self._current_status}")
                elif response.status_code == 404:
                    self.agent_id = None
                else:
                    print(f"⚠️  Heartbeat warning: {response.status_code}")

            except Exception as e:
                print(f"⚠️  Heartbeat failed: {e}")

            time.sleep(15)  # Heartbeat every 15s to reduce DB load on Aiven free-tier

    async def execute_task(self, prompt: str, files: list = None):
        """
        This method should be overridden by specific workers
        Supports FILES!
        """
        raise NotImplementedError("Subclass must implement execute_task")

    async def health_check(self):
        """Health check endpoint with hardware stats"""
        hw_stats = self.get_hardware_stats()
        return {
            "status": "healthy",
            "worker_id": self.worker_id,
            "agent_id": self.agent_id,
            "specialization": self.specialization,
            "file_support": True,
            "hardware": hw_stats
        }

    def start(self):
        """Start the worker"""
        import uvicorn

        print(f"\n{'='*60}")
        print(f"🤖 Starting {self.worker_id}")
        print(f"{'='*60}")
        print(f"Specialization: {self.specialization}")
        print(f"Port: {self.port}")
        print(f"Master: {self.master_url}")
        print(f"File Support: ✅ Enabled")
        print(f"Hardware Monitor: ✅ Enabled (CPU, RAM)")
        print(f"{'='*60}\n")

        # Try to register with master — if it fails, continue anyway
        # (the heartbeat thread will keep retrying registration)
        self.register_with_master()

        # Start heartbeat thread with hardware monitoring
        self.is_running = True
        heartbeat_thread = Thread(target=self.send_heartbeat, daemon=True)
        heartbeat_thread.start()

        print(f"\n✅ {self.worker_id} is now running!")
        print(f"📡 Listening on port {self.port}")
        print(f"💓 Sending heartbeats with hardware stats")
        print(f"📎 Ready to receive files!\n")

        # Start FastAPI server
        uvicorn.run(
            self.app,
            host="0.0.0.0",
            port=self.port,
            log_level="info"
        )
