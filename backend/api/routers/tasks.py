"""
E.V.E. Tasks Router - backend/api/routers/tasks.py

Architecture:
  React (5173)  →  FastAPI backend (8000)  →  Master Controller (8001/8002)

Message storage is handled exclusively by the master controller.
This router proxies requests and stores execution results only.
Supports multi-master failover: auto-discovers active master from DB.
"""

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from fastapi.responses import JSONResponse
from typing import Optional, List
import httpx
import uuid
import os
import asyncio
from fastapi.concurrency import run_in_threadpool

from api.deps import get_current_user
from core.database import (
    create_or_get_conversation,
    get_last_n_messages,
    get_connection,
    create_task,
    store_execution_result,
    log_system_event,
    get_active_master,
    get_all_masters,
    set_active_master,
)
from core.config import INTERNAL_API_KEY
from core import jobs

router = APIRouter(prefix="/api/tasks", tags=["tasks"])

# Fallback master URL (used if DB has no masters registered yet)
_FALLBACK_MASTER_HOST = os.getenv("MASTER_HOST", "localhost")
_FALLBACK_MASTER_PORT = os.getenv("MASTER_PORT", "8001")

# Headers for internal master ↔ backend communication
_INTERNAL_HEADERS = {"X-Internal-Key": INTERNAL_API_KEY} if INTERNAL_API_KEY else {}


# ─── Smart Master Discovery ──────────────────────────────────────────────────

def _get_master_url() -> str:
    """
    Get the URL of the currently active master from the DB.
    Falls back to env-configured host:port if no active master is found.
    """
    try:
        active = get_active_master()
        if active:
            return f"http://{active['host']}:{active['port']}"
    except Exception:
        pass
    return f"http://{_FALLBACK_MASTER_HOST}:{_FALLBACK_MASTER_PORT}"


def _get_all_master_urls() -> List[str]:
    """
    Get URLs for ALL registered masters (for failover attempts).
    Active master is listed first.
    """
    urls = []
    try:
        masters = get_all_masters()
        # Sort: active first
        masters.sort(key=lambda m: (not m.get('active', False)))
        for m in masters:
            urls.append(f"http://{m['host']}:{m['port']}")
    except Exception:
        pass
    if not urls:
        urls.append(f"http://{_FALLBACK_MASTER_HOST}:{_FALLBACK_MASTER_PORT}")
    return urls


# ─── Master readiness check ───────────────────────────────────────────────────

_master_confirmed = False  # cache: skip health poll after first success

async def wait_for_master(master_urls: List[str], retries: int = 10, delay: float = 1.5) -> bool:
    """Poll masters for readiness. Accepts pre-fetched URLs to avoid a second DB query."""
    global _master_confirmed
    if _master_confirmed:
        return True
    async with httpx.AsyncClient(timeout=3.0) as client:
        for attempt in range(retries):
            for url in master_urls:
                try:
                    resp = await client.get(f"{url}/health")
                    if resp.status_code == 200:
                        if attempt > 0:
                            print(f"   ✅ Master ready at {url} after {attempt + 1} attempts")
                        _master_confirmed = True
                        return True
                except Exception:
                    pass
            if attempt < retries - 1:
                await asyncio.sleep(delay)
    return False


# ─── Send a message ───────────────────────────────────────────────────────────

@router.post("/message")
async def send_message(
    message: str = Form(""),
    request_id: Optional[uuid.UUID] = Form(None),
    conversation_id: Optional[str] = Form(None),
    files: List[UploadFile] = File(default=[]),
    current_user: dict = Depends(get_current_user),
):
    global _master_confirmed
    user_id = str(current_user["user_id"])
    if not message.strip() and not any(file.filename for file in files):
        raise HTTPException(status_code=422, detail="Enter a message or attach a file")

    # Auto-generate conversation_id if the frontend didn't send one
    job_id = str(request_id or uuid.uuid4())
    if not conversation_id:
        conversation_id = f"{user_id}_{job_id}"

    def _db_init():
        if create_or_get_conversation(conversation_id, int(user_id)) is None:
            raise HTTPException(status_code=404, detail="Conversation not found")

    # Fetch master URLs + create conversation record in parallel-ish
    _, master_urls = await asyncio.gather(
        run_in_threadpool(_db_init),
        run_in_threadpool(_get_all_master_urls),
    )

    master_ready = await wait_for_master(master_urls, retries=10, delay=1.5)
    if not master_ready:
        await run_in_threadpool(log_system_event, "error", f"No master ready after retries - user {user_id}")
        raise HTTPException(
            status_code=503,
            detail=(
                "No master controller is responding. "
                "Make sure start_system.py has been run and wait a few seconds before retrying."
            ),
        )

    ai_response = ""
    execution_status = "completed"
    extra_files = None
    extra_file = None
    master_success = False

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=5.0)) as client:
            form_data = {
                "request_id": job_id,
                "user_id": user_id,
                "message": message,
                "conversation_id": conversation_id,
            }

            file_tuples = []
            for f in files:
                if f.filename:
                    content = await f.read()
                    file_tuples.append(
                        ("files", (f.filename, content, f.content_type or "application/octet-stream"))
                    )

            # master_urls already fetched above — reuse (no second DB query)
            last_error = None

            for master_url in master_urls:
                try:
                    response = await client.post(
                        f"{master_url}/process_message",
                        data=form_data,
                        files=file_tuples if file_tuples else None,
                        headers=_INTERNAL_HEADERS,
                    )
                    response.raise_for_status()
                    data = response.json()

                    ai_response = data.get("response", "")
                    execution_status = data.get("execution_status", "completed")
                    extra_file = data.get("file")
                    extra_files = data.get("files")
                    master_success = True

                    break  # success — stop trying other masters

                except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                    # No connection was established. It is safe to try another master.
                    last_error = e
                    print(f"⚠️  Master {master_url} failed: {e}")
                    continue  # try next master
                except httpx.HTTPStatusError as e:
                    if e.response.status_code == 409:
                        # A standby explicitly declined the request before execution.
                        last_error = e
                        continue
                    raise

            if not master_success:
                _master_confirmed = False
                raise last_error or Exception("All masters unreachable")

    except (httpx.ReadError, httpx.RemoteProtocolError, httpx.ReadTimeout):
        # A master may disconnect while another process takes over the saved job.
        for _ in range(150):
            row = await asyncio.to_thread(jobs.lookup, job_id, int(user_id))
            if not row:
                raise HTTPException(503, "Master disconnected before accepting this request")
            if row["result"] is not None:
                return JSONResponse(row["result"])
            await asyncio.sleep(1)
        raise HTTPException(504, f"Request {job_id} is still processing")
    except httpx.TimeoutException:
        _master_confirmed = False
        await run_in_threadpool(log_system_event, "error", "All master controllers timed out")
        raise HTTPException(status_code=504, detail="Master controller timed out")

    except httpx.HTTPStatusError as e:
        _master_confirmed = False
        await run_in_threadpool(log_system_event, "error", f"Master HTTP error: {e.response.status_code}")
        raise HTTPException(status_code=502, detail=f"Master controller error: {e.response.text[:200]}")

    except Exception as e:
        _master_confirmed = False
        err_detail = str(e)
        await run_in_threadpool(log_system_event, "error", f"All masters unreachable: {err_detail[:200]}")
        raise HTTPException(
            status_code=503,
            detail=(
                f"All master controllers unreachable: {err_detail}\n\n"
                "Make sure start_system.py has been run."
            ),
        )
    finally:
        pass

    payload = {"request_id": job_id, "response": ai_response, "conversation_id": conversation_id, "execution_status": execution_status}
    if extra_files:
        payload["files"] = extra_files
    if extra_file:
        payload["file"] = extra_file

    return JSONResponse(payload)


@router.get("/jobs/{request_id}")
def job_status(request_id: uuid.UUID, current_user: dict = Depends(get_current_user)):
    row = jobs.progress(str(request_id), current_user["user_id"])
    if not row:
        raise HTTPException(404, "Job not found")
    return row


@router.post("/jobs/{request_id}/cancel")
async def cancel_job(request_id: uuid.UUID, current_user: dict = Depends(get_current_user)):
    result, workers = await asyncio.to_thread(jobs.cancel, str(request_id), current_user["user_id"])
    if not result:
        raise HTTPException(404, "Job not found")
    await jobs.stop_workers(request_id, workers, _INTERNAL_HEADERS)
    return result



# ─── Fetch conversation history  ────────────────────────────────

@router.get("/history/{conversation_id}")
def get_history(
    conversation_id: str,
    limit: int = 50,
    current_user: dict = Depends(get_current_user),
):
    """Return the latest owned messages, including repeated prompts with distinct outputs."""
    conn = get_connection()
    import json
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT message_id, role, content, file_data, timestamp
            FROM messages
            WHERE conversation_id = %s AND EXISTS (
                SELECT 1 FROM conversations c
                WHERE c.conversation_id = messages.conversation_id AND c.user_id = %s
            )
            ORDER BY message_id DESC
            LIMIT %s
            """,
            (conversation_id, current_user["user_id"], max(1, min(limit, 100))),
        )
        rows = [dict(r) for r in cur.fetchall()]
    finally:
        cur.close()
        conn.close()

    rows.reverse()
    for row in rows:
        raw = row.pop("file_data", None)
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    row["files"] = parsed
                    row["file"] = parsed[-1] if parsed else None
                else:
                    row["file"] = parsed
            except (ValueError, TypeError):
                row["file"] = None
    return {"conversation_id": conversation_id, "messages": rows}


# ─── List sidebar conversations ───────────────────────────────────────────────

@router.get("/conversations")
def list_conversations(current_user: dict = Depends(get_current_user)):
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT
                c.conversation_id,
                c.started_at,
                c.last_updated,
                COUNT(DISTINCT m.message_id) AS message_count,
                (
                    SELECT COALESCE(NULLIF(TRIM(content), ''), 'File attachment')
                    FROM messages
                    WHERE conversation_id = c.conversation_id
                      AND role = 'user'
                    ORDER BY timestamp ASC
                    LIMIT 1
                ) AS preview
            FROM conversations c
            LEFT JOIN messages m ON m.conversation_id = c.conversation_id
            WHERE c.user_id = %s
              AND c.is_active = TRUE
            GROUP BY c.conversation_id, c.started_at, c.last_updated
            ORDER BY c.last_updated DESC
            LIMIT 30
            """,
            (current_user["user_id"],),
        )
        rows = cur.fetchall()
        return {"conversations": [dict(r) for r in rows]}
    finally:
        cur.close()
        conn.close()


# ─── Delete / archive a conversation ─────────────────────────────────────────

@router.delete("/conversations/{conversation_id}")
def delete_conversation(
    conversation_id: str,
    current_user: dict = Depends(get_current_user),
):
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            UPDATE conversations
            SET is_active = FALSE
            WHERE conversation_id = %s
              AND user_id = %s
            """,
            (conversation_id, current_user["user_id"]),
        )
        conn.commit()
        return {"message": "Conversation deleted"}
    finally:
        cur.close()
        conn.close()
