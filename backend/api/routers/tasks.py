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
import json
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
    store_message,
)
from core.config import INTERNAL_API_KEY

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
    conversation_id: Optional[str] = Form(None),
    files: List[UploadFile] = File(default=[]),
    current_user: dict = Depends(get_current_user),
):
    global _master_confirmed
    user_id = str(current_user["user_id"])

    # Auto-generate conversation_id if the frontend didn't send one
    if not conversation_id:
        conversation_id = f"{user_id}_{uuid.uuid4().hex[:12]}"

    def _db_init():
        create_or_get_conversation(conversation_id, int(user_id))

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
    extra_file = None
    master_success = False

    try:
        async with httpx.AsyncClient(timeout=180.0) as client:
            form_data = {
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
                    extra_file = data.get("file")
                    master_success = True

                    # If this wasn't the first (active) master, promote it
                    if master_url != master_urls[0]:
                        print(f"🔄 Failover: {master_urls[0]} → {master_url}")
                        def _promote():
                            try:
                                all_masters = get_all_masters()
                                for m in all_masters:
                                    if f"http://{m['host']}:{m['port']}" == master_url:
                                        set_active_master(m['master_id'])
                                        log_system_event("info", f"Failover: promoted {m['master_id']} to active")
                                        break
                            except Exception:
                                pass
                        await run_in_threadpool(_promote)

                    break  # success — stop trying other masters

                except Exception as e:
                    last_error = e
                    print(f"⚠️  Master {master_url} failed: {e}")
                    continue  # try next master

            if not master_success:
                _master_confirmed = False
                raise last_error or Exception("All masters unreachable")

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

    # ✅ Save the assistant message with file_data so it survives reload
    if ai_response:
        file_data_json = json.dumps(extra_file) if extra_file else None
        await run_in_threadpool(
            store_message,
            conversation_id,
            "assistant",
            ai_response,
            file_data_json,
        )

    payload = {"response": ai_response, "conversation_id": conversation_id}
    if extra_file:
        payload["file"] = extra_file

    return JSONResponse(payload)


# ─── Fetch conversation history  ────────────────────────────────

@router.get("/history/{conversation_id}")
def get_history(
    conversation_id: str,
    limit: int = 50,
    current_user: dict = Depends(get_current_user),
):
    """
    Return deduplicated message history for a conversation.

    Uses a two-step dedup:
    1. SQL: select the MINIMUM message_id for each (role, content) pair so
       that if the master controller also stored the same message, only the
       first DB row survives. Results are returned in chronological order.
    2. Python: walk the ordered list and skip any message whose (role, content)
       was already emitted — catches duplicates that differ only in timestamp.
    """
    conn = get_connection()
    import json
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT
                MIN(message_id)  AS message_id,
                role,
                content,
                MAX(file_data)   AS file_data,
                MIN(timestamp)   AS timestamp
            FROM messages
            WHERE conversation_id = %s
            GROUP BY role, content
            ORDER BY MIN(message_id) ASC
            LIMIT %s
            """,
            (conversation_id, limit),
        )
        rows = [dict(r) for r in cur.fetchall()]
    finally:
        cur.close()
        conn.close()

    # Python-level guard: skip consecutive same-role duplicates
    deduped = []
    last_role = None
    last_content = None
    for row in rows:
        normalized = (row["content"] or "").strip()
        if row["role"] == last_role and normalized == last_content:
            continue

        # Parse file_data JSON string back to dict for the frontend
        file_data_str = row.get("file_data")
        if file_data_str:
            try:
                row["file"] = json.loads(file_data_str)
            except Exception:
                row["file"] = None
        else:
            row["file"] = None

        # Remove raw text column to keep response clean
        row.pop("file_data", None)

        deduped.append(row)
        last_role = row["role"]
        last_content = normalized

    return {"conversation_id": conversation_id, "messages": deduped}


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