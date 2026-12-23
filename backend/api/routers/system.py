from fastapi import APIRouter, Depends
from api.deps import require_admin
import os
import signal
import sys
import psutil

router = APIRouter(prefix="/api/system", tags=["System"])

@router.post("/kill", dependencies=[Depends(require_admin)])
async def kill_system():
    """
    Kill the entire backend system instantly (FastAPI server + all workers).
    This intentionally does not gracefully shut down.
    """
    try:
        print("\n\n#################################################################")
        print("KILL SWITCH ACTIVATED: Forcing immediate backend shutdown...")
        print("#################################################################\n\n")

        # Get the current process (uvicorn/FastAPI)
        current_process = psutil.Process(os.getpid())
        
        # Kill all child processes (the master controller and its workers)
        children = current_process.children(recursive=True)
        # Attempt graceful termination first
        for child in children:
            try:
                child.terminate()
            except Exception:
                pass
        
        # Give them 3 seconds to clean up context, close DB connections, etc
        gone, alive = psutil.wait_procs(children, timeout=3)
        
        # Force kill any survivors
        for child in alive:
            try:
                child.kill()
            except Exception:
                pass
        
        os._exit(0)
        
        return {"status": "success", "message": "System shutdown initiated"}
    except Exception as e:
        print(f"Error during system kill: {e}")
        return {"status": "error", "message": str(e)}
