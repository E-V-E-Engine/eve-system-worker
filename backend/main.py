# =============================================================================
# MAIN BACKEND FILE
# START - uvicorn main:app --reload --port 8000
#
# Architecture:
#   React (5173) → FastAPI backend (8000) → Master Controller (8001)
#
# This file starts FastAPI on 8000 AND auto-launches the E.V.E. start_system.py.
# =============================================================================
 
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from api.routers import auth, tasks, feedback, forgot_password, verify_email, profile, logs, system
from core.console_capture import setup_console_capture
 
# Setup console capture to make logs available via API
setup_console_capture()
import subprocess
import sys
import os
import threading
import time
from io import StringIO
 
# Global subprocess output capture
subprocess_output = StringIO()
subprocess_logs = []
subprocess_lock = threading.Lock()
SUBPROCESS_LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "subprocess_output.log")
 
# Resolve frontend dist path early
_DIST = Path(__file__).parent.parent / 'frontend' / 'dist'
 
 
def capture_subprocess_output(process):
    """Read subprocess output in real-time and store it in memory.
    Note: log file writing is handled by start_system.py's _forward_output."""
    global subprocess_logs
    try:
        print("[CAPTURE] Subprocess capture thread started")
        line_count = 0
        while True:
            line = process.stdout.readline()
            if not line:
                print(f"[CAPTURE] Subprocess ended, captured {line_count} lines total")
                break
 
            line = line.rstrip('\n\r')
            with subprocess_lock:
                subprocess_logs.append(line)
                line_count += 1
                if len(subprocess_logs) > 3000:
                    subprocess_logs = subprocess_logs[-3000:]
 
            if line_count % 50 == 0:
                print(f"[CAPTURE] {line_count} lines captured so far")
 
    except Exception as e:
        print(f"[CAPTURE] Error capturing subprocess output: {e}")
        import traceback
        traceback.print_exc()
 
 
def read_subprocess_log_file():
    """Read subprocess logs from the log file (fallback method)"""
    global subprocess_logs
    try:
        if os.path.exists(SUBPROCESS_LOG_FILE):
            with open(SUBPROCESS_LOG_FILE, 'r', encoding='utf-8', errors='ignore') as f:
                lines = f.readlines()
                with subprocess_lock:
                    subprocess_logs = [line.rstrip('\n\r') for line in lines[-3000:]]
    except Exception as e:
        print(f"[LOG_FILE] Error reading log file: {e}")
 
 
def get_subprocess_logs(limit: int = 200):
    """Get recent subprocess logs"""
    with subprocess_lock:
        return subprocess_logs[-limit:] if subprocess_logs else []
 
 
app = FastAPI(title="E.V.E Backend")
 
app.add_middleware(
    CORSMiddleware,
allow_origins=[
        "http://localhost:5173", "http://localhost:3000",
        "http://127.0.0.1:5173", "http://127.0.0.1:3000",
        "http://localhost:8000",  "http://Niyati.local:5173",
        "http://parvathy.local:5173",
        "http://megha.local:5173",
        "http://KannansPC.local:5173",
        "http://127.0.0.1:8000",
        "http://Niyati.local:8000",
        "http://parvathy.local:8000",
        "http://megha.local:8000",
        "http://KannansPC.local:8000",
        "http://parvathy.local:8001",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
 
# Serve uploaded avatars as static files
static_dir = Path("static")
static_dir.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")
 
# Include all API routers BEFORE mounting the SPA
app.include_router(auth.router)
app.include_router(tasks.router)
app.include_router(feedback.router)
app.include_router(forgot_password.router)
app.include_router(verify_email.router)
app.include_router(profile.router)
app.include_router(logs.router)
app.include_router(system.router)
 
# Set subprocess logger for logs router
logs.set_subprocess_logger(get_subprocess_logs)
 
 
@app.get("/health")
def health():
    return {"status": "healthy", "port": 8000}
 
 
@app.get("/debug-path")
def debug_path():
    return {
        "dist_path": str(_DIST),
        "dist_exists": _DIST.exists(),
        "index_exists": (_DIST / "index.html").exists()
    }
 
 
# =============================================================================
# AUTO-START E.V.E. SYSTEM (master controller on 8001 + workers)
# =============================================================================
 
_eve_process = None
 
 
def _is_eve_already_running() -> bool:
    """Return True if master controller on 8001 is already alive."""
    import urllib.request
    try:
        with urllib.request.urlopen("http://parvathy.local:8001/health", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False
 
 
def _start_eve_system():
    """Launch start_system.py after uvicorn has fully bound port 8000."""
    global _eve_process
 
    time.sleep(3)
 
    import psutil
    killed_any = False
 
    for p in psutil.process_iter(['pid', 'name', 'cmdline']):
        try:
            cmd = p.info.get('cmdline') or []
            is_python = "python" in (p.info.get('name') or "").lower()
            if cmd and is_python and any("start_system.py" in arg for arg in cmd):
                print(f"\n[RELOAD] Reload detected! Killing old start_system.py (PID {p.info.get('pid')}) and workers...")
                children = p.children(recursive=True)
                for child in children:
                    try:
                        child.kill()
                    except psutil.NoSuchProcess:
                        pass
                p.kill()
                killed_any = True
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass
 
    if killed_any:
        print("   ✅ Old E.V.E. processes killed. Waiting 3s for ports to unbind...")
        time.sleep(3)
    elif _is_eve_already_running():
        print("\n⚠️  E.V.E. system already running on port 8001, but couldn't kill it automatically.")
 
    project_root = os.path.dirname(os.path.abspath(__file__))
    start_script = os.path.join(project_root, "start_system.py")
 
    if not os.path.exists(start_script):
        print(f"\n⚠️  start_system.py not found at: {start_script}")
        print("    Manually run:  python start_system.py")
        return
 
    print("\n🚀 Auto-launching E.V.E. system (master:8001 + workers)...")
 
    try:
        if os.path.exists(SUBPROCESS_LOG_FILE):
            try:
                os.remove(SUBPROCESS_LOG_FILE)
            except OSError:
                pass
 
        launch_env = os.environ.copy()
        launch_env["PYTHONUTF8"] = "1"
        launch_env["PYTHONIOENCODING"] = "utf-8"
        launch_env["PYTHONUNBUFFERED"] = "1"
        launch_env["LOG_FILE"] = SUBPROCESS_LOG_FILE
 
        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = 0x08000000
 
        _eve_process = subprocess.Popen(
            [sys.executable, start_script],
            cwd=project_root,
            env=launch_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding='utf-8',
            errors='replace',
            bufsize=1,
            **kwargs
        )
        print(f"✅ E.V.E. system launched  (PID {_eve_process.pid})")
        print(f"   Master controller → http://parvathy.local:8001/health")
        print(f"   📡 Capturing subprocess output in real-time...")
        print(f"   📝 Log file: {SUBPROCESS_LOG_FILE}")
 
        capture_thread = threading.Thread(
            target=capture_subprocess_output,
            args=(_eve_process,),
            daemon=True
        )
        capture_thread.start()
 
        def log_file_reader():
            import time as time_module
            while True:
                read_subprocess_log_file()
                time_module.sleep(2)
 
        log_thread = threading.Thread(target=log_file_reader, daemon=True)
        log_thread.start()
 
        print(f"   ✓ Output capture started (PIPE + LOG FILE)")
 
    except Exception as e:
        print(f"❌ Failed to launch E.V.E. system: {e}")
        print(f"   Run manually:  python start_system.py")
        import traceback
        traceback.print_exc()
 
 
threading.Thread(target=_start_eve_system, daemon=True).start()
 
 
# =============================================================================
# SPA — mount entire dist folder last, html=True serves index.html as fallback
# This correctly serves all static files (images, videos, fonts) AND
# falls back to index.html for all React routes.
# =============================================================================
 
if _DIST.exists():
    app.mount('/', StaticFiles(directory=str(_DIST), html=True), name='spa')
 
 
# =============================================================================
# ENTRY POINT — allows `python main.py` as well as `uvicorn main:app`
# =============================================================================
 
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
 
 
 