"""
Start E.V.E. System — Master (port 8001) + All Workers
Run: python start_system.py
"""

import subprocess
import threading
import time
import sys
import os
import socket
import requests
from pathlib import Path
from dotenv import load_dotenv

# Force UTF-8 output so emoji in print() don't crash on Windows CP1252 consoles
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

# ─────────────────────────────────────────────────────────────
# PIPE MODE — when launched by main.py, LOG_FILE env var is set.
# In this mode we must NOT use CREATE_NEW_CONSOLE; instead we
# pipe every child's stdout back through our own stdout so main.py
# can read it and serve it to the frontend.
# ─────────────────────────────────────────────────────────────
_LOG_FILE = os.environ.get("LOG_FILE", "")
_PIPE_MODE = bool(_LOG_FILE)   # True when spawned by main.py

# When running standalone the shared log file lives next to this script
_STANDALONE_LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "subprocess_output.log")

# Always write worker output to the shared log so the frontend can read it
_ACTIVE_LOG_FILE = _LOG_FILE if _PIPE_MODE else _STANDALONE_LOG_FILE

# In standalone mode, clear the log file so the frontend sees a fresh session
if not _PIPE_MODE:
    try:
        open(_STANDALONE_LOG_FILE, "w", encoding="utf-8").close()
    except IOError:
        pass


def _forward_output(proc, label: str):
    """Read lines from proc.stdout, print to our console AND write to the
    shared log file so the frontend Agent Terminal always receives them.
    Always writes to the log file — even in PIPE_MODE — so that after a
    uvicorn --reload (where the pipe to main.py breaks) the log file
    keeps growing and the /logfile endpoint serves fresh data."""
    prefix = f"[{label}] "
    log_fh = None
    try:
        log_fh = open(_ACTIVE_LOG_FILE, "a", encoding="utf-8", errors="replace")
        for raw in proc.stdout:
            line = raw.rstrip("\n\r")
            out = prefix + line
            try:
                print(out, flush=True)
            except Exception:
                pass
            # Write to the shared log file (handle kept open for performance)
            try:
                log_fh.write(out + "\n")
                log_fh.flush()
            except Exception:
                pass
    except Exception:
        pass
    finally:
        if log_fh:
            try:
                log_fh.close()
            except Exception:
                pass

# ─────────────────────────────────────────────────────────────
# ALWAYS LOAD ROOT .env (single source of truth)
# ─────────────────────────────────────────────────────────────
ROOT_DIR = Path(__file__).resolve().parent
ENV_PATH = ROOT_DIR / ".env"

load_dotenv(ENV_PATH)

# ensure all subprocesses inherit the same env
ENV = os.environ.copy()
ENV["PYTHONUTF8"] = "1"          # force UTF-8 so emoji in print() don't crash workers
ENV["PYTHONIOENCODING"] = "utf-8"
ENV["PYTHONUNBUFFERED"] = "1"    # disable Python output buffering so pipe gets lines immediately

# ─────────────────────────────────────────────────────────────
# move working directory to backend root
# ─────────────────────────────────────────────────────────────
os.chdir(ROOT_DIR)

print("=" * 70)
print("🚀 STARTING E.V.E. SYSTEM")
print("=" * 70)

# ─────────────────────────────────────────────────────────────
# read master config FROM ROOT ENV
# ─────────────────────────────────────────────────────────────
master_host = os.getenv("MASTER_HOST", "localhost")
master_port = int(os.getenv("MASTER_PORT", 8001))

print(f"\n📡 Master will bind to: http://{master_host}:{master_port}")

# ─────────────────────────────────────────────────────────────
# check port availability
# ─────────────────────────────────────────────────────────────
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
    if s.connect_ex(("localhost", master_port)) == 0:
        print(f"\n⚠️  Port {master_port} already in use")
        print(f"Check: http://localhost:{master_port}/health")
        sys.exit(0)

# ─────────────────────────────────────────────────────────────
# LOG DIRECTORY  (logs/ lives next to start_system.py)
# ─────────────────────────────────────────────────────────────
LOGS_DIR = ROOT_DIR / "logs"
LOGS_DIR.mkdir(exist_ok=True)

# Open a file handle for tee-style logging (optional, kept for debugging)
def open_log(name: str):
    log_path = LOGS_DIR / f"{name}.log"
    return open(log_path, "w", encoding="utf-8", buffering=1)

# ─────────────────────────────────────────────────────────────
# Subprocess launch flags — always pipe stdout so we can tee to
# both the console and subprocess_output.log for the frontend.
# ─────────────────────────────────────────────────────────────
def make_popen_kwargs():
    return dict(
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )


# ─────────────────────────────────────────────────────────────
# START MASTERS (primary + standby)
# ─────────────────────────────────────────────────────────────
print("\n1️⃣  Starting Master Controllers...")

master_script = ROOT_DIR / "master_controller" / "master_controller.py"

if not master_script.exists():
    print(f"Missing: {master_script}")
    sys.exit(1)

# Define masters to launch: (id, port)
MASTERS = [
    ("master-1", master_port),       # primary on configured port (default 8001)
    # ("master-2", master_port + 1),   # standby disabled temporarily to save Aiven DB connections
]

master_processes = []

for mid, mport in MASTERS:
    # Each master gets its own identity via env vars
    master_env = ENV.copy()
    master_env["MASTER_ID"]   = mid
    master_env["MASTER_PORT"] = str(mport)

    p = subprocess.Popen(
        [sys.executable, str(master_script)],
        cwd=str(master_script.parent),
        env=master_env,
        **make_popen_kwargs(),
    )
    master_processes.append((mid, mport, p))
    print(f"   {mid} PID: {p.pid}  (port {mport})")
    time.sleep(2)

# Keep reference to primary for shutdown
master_process = master_processes[0][2]

# Forward stdout from ALL masters (not just primary) so standby logs are visible
for mid, mport, proc in master_processes:
    label = mid.upper().replace("-", "_")
    threading.Thread(
        target=_forward_output,
        args=(proc, label),
        daemon=True,
    ).start()


# ─────────────────────────────────────────────────────────────
# wait for health on all masters
# ─────────────────────────────────────────────────────────────
def wait_for_master(host, port, timeout=60):

    url = f"http://{host}:{port}/health"
    start = time.time()

    print(f"   Polling: {url}")

    while time.time() - start < timeout:
        try:
            r = requests.get(url, timeout=2)
            if r.status_code == 200:
                if r.json().get("status") == "ok":
                    print(f"\n   ✅ Master healthy ({int(time.time()-start)}s)")
                    return True
        except Exception:
            pass

        print(f"   Waiting... {int(time.time()-start)}s", end="\r")
        time.sleep(2)

    print("\n❌ Master failed to start")
    return False


for mid, mport, proc in master_processes:
    print(f"\n   Waiting for {mid} on port {mport}...")
    if not wait_for_master("localhost", mport, timeout=45):
        print(f"   ⚠️  {mid} did not start in time — continuing anyway")

time.sleep(3)


# ─────────────────────────────────────────────────────────────
# START WORKERS
# ─────────────────────────────────────────────────────────────
print("\n2 Starting Workers...")

"""workers = [
    ("Coding Worker",        "workers/coding_worker.py"),
    ("Documentation Worker", "workers/doc_worker.py"),
    ("Analysis Worker",      "workers/analysis_worker.py"),
]
"""

worker_processes = []

"""for name, rel in workers:

    script = ROOT_DIR / rel

    if not script.exists():
        print(f"  Missing worker script: {script}")
        continue

    print(f"   Starting {name}...")

    p = subprocess.Popen(
        [sys.executable, str(script)],
        cwd=str(ROOT_DIR / "workers"),   # CWD = workers/ so local imports resolve
        env=ENV,
        **make_popen_kwargs(),
    )

    label = name.replace(" Worker", "").upper()
    worker_processes.append({"name": name, "rel": rel, "process": p, "label": label})
    print(f"   {name} PID: {p.pid}")

    threading.Thread(
        target=_forward_output,
        args=(p, label),
        daemon=True,
    ).start()

    time.sleep(4)"""

"""def worker_watcher():
    
    while True:
        time.sleep(5)
        for w in worker_processes:
            p = w["process"]
            if p.poll() is not None:
                print(f"\n⚠️  {w['name']} died (exit code {p.returncode}). Restarting...")
                script = ROOT_DIR / w["rel"]
                new_p = subprocess.Popen(
                    [sys.executable, str(script)],
                    cwd=str(ROOT_DIR / "workers"),
                    env=ENV,
                    **make_popen_kwargs(),
                )
                threading.Thread(
                    target=_forward_output,
                    args=(new_p, w["label"]),
                    daemon=True,
                ).start()
                w["process"] = new_p
                print(f"   🔄 Restarted {w['name']} (new PID: {new_p.pid})")

threading.Thread(target=worker_watcher, daemon=True).start()"""


# ─────────────────────────────────────────────────────────────
# FINAL STATUS
# ─────────────────────────────────────────────────────────────
time.sleep(5)

print("\n" + "=" * 70)
print("✅ E.V.E. SYSTEM RUNNING")
print("=" * 70)

for mid, mport, proc in master_processes:
    role = "ACTIVE" if mid == "master-1" else "STANDBY"
    print(f"\n{mid} ({role}): http://localhost:{mport}")
    print(f"   Health: http://localhost:{mport}/health")

print(f"\nWorkers: http://localhost:{master_port}/list_workers")

print("\nBackend : http://localhost:8000")
print("Frontend: http://localhost:5173")

print("\n🛡️  Failover: If master-1 dies, master-2 auto-promotes to ACTIVE")
print("Press Ctrl+C to stop")

# ─────────────────────────────────────────────────────────────
# shutdown
# ─────────────────────────────────────────────────────────────
try:
    master_process.wait()

except KeyboardInterrupt:

    print("\nStopping services...")

    for mid, mport, proc in master_processes:
        proc.terminate()
        print(f"   Stopped {mid}")

    for w in worker_processes:
        p = w["process"]
        try:
            p.terminate()
        except (OSError, AttributeError):
            pass

    print("Stopped")

