"""Opt-in process crash test. EVE_TEST_PG_BIN must contain initdb and pg_ctl."""
import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]


def serve(role, port):
    import uvicorn
    sys.path[:0] = [str(BACKEND / "master_controller"), str(BACKEND / "workers"), str(BACKEND)]
    if role == "api":
        from fastapi import FastAPI, Header
        from api.routers import tasks
        from api.deps import get_current_user

        def test_user(x_test_user: int = Header(default=1)):
            return {"user_id": x_test_user}

        app = FastAPI()
        app.include_router(tasks.router)
        app.dependency_overrides[get_current_user] = test_user

        @app.get("/health")
        def health():
            return {"status": "ok"}
    elif role in ("coding", "analysis"):
        from worker_base import BaseWorker
        if role == "coding":
            from coding_worker import CodingWorker as Worker
        else:
            from analysis_worker import AnalysisWorker as Worker

        def chat(model, messages, **kwargs):
            with open(role + ".calls", "a") as log:
                print("provider", file=log)
            assert "saved input" in messages[-1]["content"]
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=role + " answer"))])

        class PausedWorker(Worker):
            async def continue_checkpoint(self, data):
                # Pause after parsing and committing the inputs, before consuming them.
                if not Path("resume-models").exists():
                    Path(role + ".ready").touch()
                    await asyncio.sleep(90)
                return await super().continue_checkpoint(data)

        worker = PausedWorker.__new__(PausedWorker)
        BaseWorker.__init__(worker, role, role, port)
        worker.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=chat)))
        worker.api_provider = "groq"
        worker.model = "test"
        worker.dashboard_log = lambda *_: None
        app = worker.app
    elif role == "worker":
        from worker_base import BaseWorker

        class CountingWorker(BaseWorker):
            async def execute_task(self, prompt, files=None):
                with open("counts.txt", "a") as counts:
                    print(prompt, file=counts)
                if prompt == "document":
                    checkpoint = {
                        "response": {"result": "Recovered document body", "success": True},
                        "format": {"type": "docx", "title": "Recovery"},
                    }
                    await self.save_checkpoint(checkpoint)
                    return await self.continue_checkpoint(checkpoint)
                if prompt in ("stop-running", "hang"):
                    try:
                        await asyncio.sleep(60)
                    except asyncio.CancelledError:
                        Path("stopped-" + prompt).touch()
                        raise
                if prompt == "uncertain":
                    await asyncio.sleep(60)
                if prompt == "first":
                    while not Path("release").exists():
                        await asyncio.sleep(0.1)
                return {"success": True, "result": "finished " + prompt}

            async def continue_checkpoint(self, data):
                if not Path("restart").exists():
                    Path("checkpoint").touch()
                    await asyncio.sleep(60)
                return await super().continue_checkpoint(data)

            async def resume_task(self, data):
                from doc_worker import DocumentationWorker
                with open("renders.txt", "a") as log:
                    print("render", file=log)
                return await DocumentationWorker.resume_task(self, data)

        app = CountingWorker("counter", "analysis", port).app
    else:
        import master_controller as m
        # Replace only external AI and local metrics persistence.
        m.IntelligentRouter = lambda key: SimpleNamespace(
            client=None, task_queue=m.DispatchQueue(), tracker=None,
            planner=SimpleNamespace(plan_task=lambda message, files: {
                "steps": ["coding", "analysis"], "is_multi_step": True,
                "graph": [m.Step(role, role, role + " task") for role in ("coding", "analysis")],
            } if message == "parallel" else {"steps": ["analysis"], "is_multi_step": False}),
            cache=SimpleNamespace(get=lambda *a, **k: None, set=lambda *a, **k: None),
            memory=SimpleNamespace(check_and_match_thread=lambda *a: (None, "test"),
                                   create_thread=lambda **kwargs: None),
            context_manager=SimpleNamespace(get_smart_context=lambda *a: ("", None)),
            validator=SimpleNamespace(validate_answer=lambda *a, **k: {"quality_score": 9, "should_retry": False}),
            select_best_worker=lambda _, agents: agents[0] if agents else None,
            log_result=lambda *a: None,
        )
        app = m.app
    uvicorn.run(app, host="127.0.0.1", port=int(port), log_level="warning")


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def until(check, timeout=35):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.15)
    raise AssertionError("Timed out waiting for " + check.__name__)


@unittest.skipUnless(os.getenv("EVE_TEST_PG_BIN"), "Set EVE_TEST_PG_BIN for disposable PostgreSQL")
class RecoveryTest(unittest.TestCase):
    def test_kill_and_recover(self):
        import httpx
        import psycopg2
        pg = Path(os.environ["EVE_TEST_PG_BIN"])
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        dbport, masterport, workerport = port(), port(), port()
        db = root / "db"
        password = uuid.uuid4().hex
        (root / "pw").write_text(password + "\n")
        subprocess.run([str(pg / "initdb"), "-D", str(db), "-U", "eve", "--auth=scram-sha-256",
                        "--pwfile", str(root / "pw"), "--no-locale", "-E", "UTF8"],
                       check=True, stdout=subprocess.DEVNULL)
        ctl = [str(pg / "pg_ctl"), "-D", str(db)]
        # Debian's default Unix socket directory belongs to the postgres service.
        # This disposable cluster runs as the test user and only needs loopback TCP.
        options = f"-p {dbport} -h 127.0.0.1"
        if os.name != "nt":
            options += " -c unix_socket_directories=''"
        log = root / "pg.log"
        try:
            subprocess.run(ctl + ["-l", str(log), "-o", options, "-w", "start"], check=True)
        except subprocess.CalledProcessError:
            if log.exists():
                print(log.read_text(errors="replace")[-2000:], file=sys.stderr)
            raise
        self.addCleanup(subprocess.run, ctl + ["-m", "fast", "-w", "stop"], check=True)
        conn = psycopg2.connect(host="127.0.0.1", port=dbport, user="eve", password=password, dbname="postgres")
        self.addCleanup(conn.close)
        conn.autocommit = True
        cur = conn.cursor()
        key = uuid.uuid4().hex
        env = dict(os.environ, ENV="development", DEV_DB_HOST="127.0.0.1", DEV_DB_PORT=str(dbport),
                   DEV_DB_NAME="postgres", DEV_DB_USER="eve", DEV_DB_PASSWORD=password,
                   MASTER_PORT=str(masterport), MASTER_ADVERTISE_HOST="127.0.0.1",
                   INTERNAL_API_KEY=key, GROQ_API_KEY="test",
                   EVE_RECEIPT_DIR=str(root / "receipts"),
                   SECRET_KEY="test", PYTHONUTF8="1", NO_PROXY="127.0.0.1,localhost")
        client = httpx.Client(trust_env=False, headers={"X-Internal-Key": key}, timeout=40)
        self.addCleanup(client.close)

        def launch(role, number):
            proc = subprocess.Popen([sys.executable, "-B", "-u", __file__, role, str(number)], cwd=root, env=env)
            def stop():
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(10)
            self.addCleanup(stop)
            def ready():
                if proc.poll() is not None:
                    self.fail(role + " failed at startup")
                try:
                    return client.get(f"http://127.0.0.1:{number}/health", timeout=0.5).is_success
                except (httpx.ConnectError, httpx.TimeoutException):
                    return False
            until(ready)
            return stop

        def scalar(sql):
            cur.execute(sql)
            return cur.fetchone()[0]

        kill_worker = launch("worker", workerport)
        apiport = port()
        launch("api", apiport)
        api = f"http://127.0.0.1:{apiport}/api/tasks"
        kill_master = launch("master", masterport)
        until(lambda: scalar("SELECT count(*) FROM master_states WHERE is_active"))
        cur.execute("INSERT INTO users(email,password_hash) VALUES ('test@example.invalid','disabled')")
        url = f"http://127.0.0.1:{masterport}"
        register = dict(agent_name="counter", capability="analysis", host="127.0.0.1", port=workerport)
        client.post(url + "/register_agent", json=register).raise_for_status()
        requests = [dict(request_id=str(uuid.uuid4()), user_id="1", message=name) for name in ("first", "second")]
        def send(data):
            return client.post(url + "/process_message", data=data)
        def cancel_and_check(pool, prompt, expected):
            data = dict(request_id=str(uuid.uuid4()), user_id="1", message=prompt)
            pending = pool.submit(client.post, api + "/message", data=data)
            status = api + "/jobs/" + data["request_id"]
            def ready_to_stop():
                steps = client.get(status).json().get("steps", [])
                return steps and steps[0]["status"] == expected
            until(ready_to_stop)
            step = client.get(status).json()["steps"][0]
            self.assertEqual(step["capability"], "analysis")
            if expected == "running":
                self.assertEqual(step["worker"], "counter")
                until(lambda: prompt in (root / "counts.txt").read_text())
            stop = status + "/cancel"
            self.assertEqual(client.post(stop, headers={"X-Test-User": "2"}).status_code, 404)
            result = client.post(stop).json()
            self.assertEqual(result["execution_status"], "cancelled")
            self.assertEqual(client.post(stop).json(), result)
            self.assertEqual(pending.result(timeout=6).json(), result)
            self.assertEqual(send(data).json(), result)
            if expected == "running":
                until(lambda: (root / ("stopped-" + prompt)).exists())
            return status

        with ThreadPoolExecutor(4) as pool:
            first = pool.submit(client.post, api + "/message", data=requests[0])
            until(lambda: (root / "counts.txt").exists())
            pool.submit(send, requests[0])
            pool.submit(send, requests[1])
            until(lambda: scalar("SELECT count(*) FROM user_tasks WHERE task_status='pending'") == 1)
            queued = cancel_and_check(pool, "stop-queued", "queued")
            owner = scalar("SELECT owner FROM eve_jobs WHERE request->>'message'='first'")
            kill_master()
            kill_master = launch("master", masterport)
            until(lambda: scalar("SELECT owner FROM eve_jobs WHERE request->>'message'='first'") != owner)
            time.sleep(0.8)
            self.assertEqual((root / "counts.txt").read_text().splitlines(), ["first"])
            (root / "release").touch()
            # Recovery must start by itself, before any client retries.
            until(lambda: scalar("SELECT count(*) FROM eve_jobs WHERE result IS NOT NULL") == 2)
            self.assertEqual(first.result(timeout=5).json()["response"], "finished first")
            for data in requests:
                reply = send(data)
                self.assertEqual(reply.json()["response"], "finished " + data["message"])
                self.assertEqual(reply.json()["request_id"], data["request_id"])
                status_url = api + "/jobs/" + data["request_id"]
                self.assertEqual(client.get(status_url).json(), reply.json())
                self.assertEqual(client.get(status_url, headers={"X-Test-User": "2"}).status_code, 404)
            self.assertEqual(send({**requests[0], "message": "changed"}).status_code, 422)
        self.assertEqual((root / "counts.txt").read_text().splitlines(), ["first", "second"])
        self.assertEqual(scalar("SELECT count(*) FROM execution_results WHERE success"), 2)
        self.assertEqual(scalar("SELECT count(*) FROM messages"), 6)
        self.assertEqual(client.get(queued).json()["execution_status"], "cancelled")
        self.assertEqual(scalar("SELECT count(*) FROM user_tasks WHERE task_status='completed'"), 2)

        # Interrupt the document between generation and rendering. Restart the master first.
        import base64
        import io
        from docx import Document
        document = dict(request_id=str(uuid.uuid4()), user_id="1", message="document")
        with ThreadPoolExecutor(2) as pool:
            original = pool.submit(client.post, api + "/message", data=document)
            until(lambda: (root / "checkpoint").exists())
            kill_master()
            kill_worker()
            (root / "restart").touch()
            kill_master = launch("master", masterport)
            kill_worker = launch("worker", workerport)
            client.post(url + "/register_agent", json=register).raise_for_status()
            result = original.result(timeout=35).json()
            self.assertEqual(result["execution_status"], "completed", result)
            doc = Document(io.BytesIO(base64.b64decode(result["file"]["content"])))
            self.assertIn("Recovered document body", [p.text for p in doc.paragraphs])
            self.assertEqual(send(document).json(), result)
            self.assertEqual((root / "renders.txt").read_text().splitlines(), ["render"])
            uncertain = dict(request_id=str(uuid.uuid4()), user_id="1", message="uncertain")
            pending = pool.submit(client.post, api + "/message", data=uncertain)
            until(lambda: "uncertain" in (root / "counts.txt").read_text())
            kill_master()
            kill_worker()
            launch("worker", workerport)
            kill_master = launch("master", masterport)
            client.post(url + "/register_agent", json=register).raise_for_status()
            failed = pending.result(timeout=35).json()
            self.assertEqual(failed["execution_status"], "failed")
            self.assertIn("Review", failed["response"])
            self.assertEqual(send(uncertain).json(), failed)
            worker_url = f"http://127.0.0.1:{workerport}"
            saved = client.get(worker_url + "/executions/" + document["request_id"] + ".single.1")
            self.assertEqual(saved.json()["file"], result["file"])
            payload = {"execution_id": document["request_id"] + ".single.1", "prompt": "document"}
            self.assertEqual(client.post(worker_url + "/execute", json=payload).json(), saved.json())
            payload["prompt"] = "different"
            self.assertEqual(client.post(worker_url + "/execute", json=payload).status_code, 409)
            payload = {"execution_id": uncertain["request_id"] + ".single.1", "prompt": "uncertain"}
            self.assertEqual(client.post(worker_url + "/execute", json=payload).status_code, 409)
        self.assertEqual((root / "counts.txt").read_text().splitlines(),
                         ["first", "second", "document", "uncertain"])

        with ThreadPoolExecutor(1) as pool:
            running = cancel_and_check(pool, "stop-running", "running")
        # A queued job can be cancelled before its first user_tasks row exists.
        self.assertEqual(scalar("SELECT count(*) FROM eve_jobs WHERE result->>'execution_status'='cancelled'"), 2)
        self.assertEqual(scalar("SELECT count(*) FROM user_tasks WHERE task_status IN ('pending','assigned')"), 0)
        self.assertEqual(scalar("SELECT count(*) FROM user_tasks WHERE task_desc LIKE '%stop-running%' AND task_status='cancelled'"), 1)

        until(lambda: scalar("SELECT status FROM ai_agents WHERE agent_name='counter'") == "idle")
        history = api + "/history/" + result["conversation_id"]
        self.assertEqual(client.get(history).json()["messages"][-1]["file"], result["file"])
        self.assertEqual(client.get(history, headers={"X-Test-User": "2"}).json()["messages"], [])
        hung = dict(request_id=str(uuid.uuid4()), user_id="1", message="hang")
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(send, hung)
            until(lambda: "hang" in (root / "counts.txt").read_text())
            cur.execute("UPDATE eve_jobs SET deadline=now() WHERE id=%s", (hung["request_id"],))
            timeout = pending.result(timeout=10).json()
            self.assertEqual(timeout["execution_status"], "timed_out", timeout)
            until(lambda: (root / "stopped-hang").exists())
            self.assertEqual(send(hung).json(), timeout)

        # Exercise the production worker classes with only the model provider replaced.
        cur.execute("UPDATE ai_agents SET status='failed' WHERE agent_name='counter'")
        ports = {"coding": port(), "analysis": port()}
        stops = []
        for role, number in ports.items():
            stops.append(launch(role, number))
            client.post(url + "/register_agent", json={
                **register, "agent_name": role, "capability": role, "port": number,
            }).raise_for_status()
        parallel = dict(request_id=str(uuid.uuid4()), user_id="1", message="parallel")
        files = {"files": ("example.txt", b"saved input", "text/plain")}
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(client.post, api + "/message", data=parallel, files=files)
            until(lambda: all((root / (role + ".ready")).exists() for role in ports))
            kill_master()
            for stop in stops:
                stop()
            self.assertFalse(list(root.glob("*.calls")))
            (root / "resume-models").touch()
            for role, number in ports.items():
                launch(role, number)
            launch("master", masterport)
            result = future.result(timeout=35).json()
            self.assertEqual(result["execution_status"], "completed", result)
            replay = client.post(url + "/process_message", data=parallel, files=files)
            self.assertEqual(replay.json(), result)
            for role, number in ports.items():
                self.assertIn(role + " answer", result["response"])
                key = f"{parallel['request_id']}.{role}.1"
                receipt = f"http://127.0.0.1:{number}/executions/{key}"
                self.assertEqual(client.post(receipt + "/resume").json()["result"], role + " answer")
                self.assertEqual((root / (role + ".calls")).read_text().splitlines(), ["provider"])
            self.assertEqual(scalar("SELECT count(*) FROM execution_results WHERE success"), 5)
            self.assertEqual(client.get(running).json()["execution_status"], "cancelled")
            self.assertEqual(send(hung).json(), timeout)
            self.assertEqual(client.get(url + "/metrics", headers={"X-Internal-Key": "wrong"}).status_code, 401)
            metrics = client.get(url + "/metrics").text
            for state in ("queued", "claimed", "overdue"):
                self.assertIn(f"eve_jobs_{state} 0\n", metrics)
            self.assertEqual((root / "counts.txt").read_text().splitlines(),
                             ["first", "second", "document", "uncertain", "stop-running", "hang"])


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in ("api", "master", "worker", "coding", "analysis"):
        serve(*sys.argv[1:])
    else:
        unittest.main()
