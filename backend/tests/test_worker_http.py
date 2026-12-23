"""Exercise the real worker HTTP route in separate loopback processes."""

import asyncio
import importlib
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

try:
    import fastapi  # noqa: F401
    import httpx
    import uvicorn  # noqa: F401
except ImportError:
    httpx = None


BACKEND = Path(__file__).resolve().parents[1]
SERVER = """
import asyncio
import socket
import uvicorn
from worker_base import BaseWorker

class TestWorker(BaseWorker):
    async def execute_task(self, prompt, files=None):
        if prompt == "hold":
            await asyncio.sleep(1)
        if prompt == "failed result":
            return {"result": "failed", "success": False, "file": {}}
        return {"result": prompt, "success": True, "received": len(files or [])}

worker = TestWorker("test-worker", "analysis", 0)
sock = socket.socket()
sock.bind(("127.0.0.1", 0))
sock.listen()
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(worker.app, log_level="error")).run(sockets=[sock])
"""


@unittest.skipIf(httpx is None, "Install the backend's FastAPI and HTTP dependencies")
class WorkerHttpTests(unittest.IsolatedAsyncioTestCase):
    async def start_worker(self):
        env = {**os.environ, "INTERNAL_API_KEY": "eve-loopback-test-key", "PYTHONDONTWRITEBYTECODE": "1"}
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-B", "-c", SERVER, cwd=BACKEND / "workers", env=env,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )

        async def stop():
            if process.returncode is None:
                process.terminate()
                await asyncio.wait_for(process.wait(), 5)

        self.addAsyncCleanup(stop)
        port = int(await asyncio.wait_for(process.stdout.readline(), 10))
        return f"http://127.0.0.1:{port}"

    async def test_authentication_capacity_and_attachment_forwarding(self):
        first, second = await asyncio.gather(self.start_worker(), self.start_worker())
        headers = {"X-Internal-Key": "eve-loopback-test-key"}
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            for _ in range(40):
                try:
                    if (await client.get(first + "/health")).is_success:
                        break
                except httpx.ConnectError:
                    pass
                await asyncio.sleep(0.05)
            else:
                self.fail("Worker did not become healthy")
            unauthenticated = await client.post(first + "/execute", json={"prompt": "ignored"})
            self.assertEqual(unauthenticated.status_code, 401)

            payload = {"prompt": "hold", "files": [{"filename": "example.txt"}]}
            running = asyncio.create_task(client.post(first + "/execute", json=payload, headers=headers))
            try:
                for _ in range(30):
                    response = await client.post(first + "/execute", json={"prompt": "overlap"}, headers=headers)
                    if response.status_code == 429:
                        break
                    await asyncio.sleep(0.025)
                else:
                    self.fail("The worker accepted overlapping work")
                independent = await client.post(second + "/execute", json={"prompt": "independent"}, headers=headers)
                self.assertEqual(independent.json()["result"], "independent")
                self.assertFalse(running.done())
            finally:
                result = await running
            self.assertEqual(result.json()["received"], 1)
            self.assertTrue(result.json()["success"])

    @unittest.skipUnless(
        all(importlib.util.find_spec(name) for name in ("psycopg2", "openai", "groq")),
        "Install the pinned master dependencies",
    )
    async def test_multi_step_returns_all_documents_in_order(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "unused-test-key", "ENV": "development"}):
            sys.path.insert(0, str(BACKEND / "master_controller"))
            self.addCleanup(sys.path.remove, str(BACKEND / "master_controller"))
            master = importlib.import_module("master_controller")
        files = [{"filename": "first.pdf"}, {"filename": "second.pdf"}]

        async def produce(*args, step_id, **kwargs):
            return "done", {"validation_passed": True, "file": files[int(step_id)]}

        with patch.object(master, "execute_single_step", produce):
            _, extra = await master.execute_multi_step(
                {"steps": ["documentation", "documentation"]}, "two reports", [], "", [], "demo", "1"
            )
        self.assertEqual(extra["files"], files)
        self.assertEqual(extra["file"], files[-1])

    @unittest.skipUnless(
        all(importlib.util.find_spec(name) for name in ("psycopg2", "openai", "groq")),
        "Install the pinned master dependencies",
    )
    async def test_master_dispatch_records_failed_file_response(self):
        from urllib.parse import urlsplit

        with patch.dict(os.environ, {"GROQ_API_KEY": "unused-test-key", "ENV": "development"}):
            sys.path.insert(0, str(BACKEND / "master_controller"))
            self.addCleanup(sys.path.remove, str(BACKEND / "master_controller"))
            master = importlib.import_module("master_controller")
        address = urlsplit(await self.start_worker())
        agent = {
            "agent_id": 1, "agent_name": "test-worker", "capability": "analysis",
            "host": address.hostname, "port": address.port, "status": "idle",
        }
        self.mock_router = SimpleNamespace(
            task_queue=master.DispatchQueue(),
            context_manager=SimpleNamespace(get_smart_context=lambda *args: ("", None)),
            select_best_worker=lambda _, agents: agents[0] if agents else None,
            validator=SimpleNamespace(
                validate_answer=lambda *args, **kwargs: {
                    "is_complete": True, "quality_score": 9, "should_retry": False,
                },
            ),
            log_result=lambda *args: None,
        )
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            for _ in range(40):
                try:
                    if (await client.get(address.geturl() + "/health")).is_success:
                        break
                except httpx.ConnectError:
                    pass
                await asyncio.sleep(0.05)
            else:
                self.fail("Worker did not become healthy")
            with (
                patch.object(master, "INTERNAL_API_KEY", "eve-loopback-test-key"),
                patch.object(master.WorkerExecutor, "_client", client),
                patch.object(master, "router", self.mock_router),
                patch.object(master, "create_task", return_value=42),
                patch.object(master, "get_available_agents", return_value=[agent]),
                patch.object(master, "assign_task_to_agent"),
                patch.object(master, "store_execution_result") as record,
            ):
                _, failed = await master.execute_single_step(
                    "analysis", "failed result", [], "", [], "test", "1",
                )
                self.assertFalse(failed["validation_passed"])
                self.assertNotIn("file", failed)
                self.assertIs(record.call_args.args[3], False)
                self.assertEqual(record.call_count, 1)

                response, good = await master.execute_single_step(
                    "analysis", "successful result", [], "", [], "test", "1",
                )
                self.assertTrue(good["validation_passed"])
                self.assertEqual(response, "successful result")
                self.assertIs(record.call_args.args[3], True)
