"""PostgreSQL recovery journal. Each transaction ends before any HTTP or model call."""
import asyncio
import logging
import os
import httpx
import json
import uuid
from contextlib import contextmanager

from psycopg2.extras import Json

from core.database import get_connection


JOB_TIMEOUT = int(os.getenv("EVE_JOB_TIMEOUT_SECONDS", "270"))
if JOB_TIMEOUT <= 0:
    raise ValueError("EVE_JOB_TIMEOUT_SECONDS must be positive")


def install(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS eve_jobs (
            id UUID PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(user_id),
            conversation_id VARCHAR(100) NOT NULL REFERENCES conversations(conversation_id),
            fingerprint TEXT NOT NULL,
            request JSONB,
            result JSONB,
            owner UUID,
            lease_until TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            user_message INTEGER
        );
        ALTER TABLE eve_jobs ADD COLUMN IF NOT EXISTS deadline TIMESTAMPTZ;
        UPDATE eve_jobs SET deadline=created_at + %s * interval '1 second'
            WHERE deadline IS NULL AND result IS NULL;
        CREATE INDEX IF NOT EXISTS eve_deadline ON eve_jobs(deadline) WHERE result IS NULL;
        CREATE INDEX IF NOT EXISTS eve_pending ON eve_jobs(created_at) WHERE result IS NULL;
        CREATE TABLE IF NOT EXISTS eve_steps (
            job UUID REFERENCES eve_jobs(id) ON DELETE CASCADE,
            step TEXT,
            task_id INTEGER NOT NULL REFERENCES user_tasks(task_id),
            attempt INTEGER DEFAULT 1,
            worker JSONB,
            feedback TEXT DEFAULT '',
            result JSONB,
            PRIMARY KEY(job, step)
        )
    """, (JOB_TIMEOUT,))


@contextmanager
def transaction():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def lookup(job, user):
    with transaction() as cur:
        cur.execute("""SELECT fingerprint, conversation_id, result, owner IS NOT NULL AS running
                       FROM eve_jobs WHERE id=%s AND user_id=%s""", (job, user))
        return cur.fetchone()


def progress(job, user):
    with transaction() as cur:
        cur.execute("""SELECT conversation_id, result, owner IS NOT NULL AS running,
                       request->'plan' AS plan, request->>'direct_started' AS direct
                       FROM eve_jobs WHERE id=%s AND user_id=%s""", (job, user))
        row = cur.fetchone()
        if not row or row["result"] is not None:
            return row and row["result"]
        cur.execute("""SELECT s.step, s.worker->>'agent_name' AS worker, s.attempt,
                              t.task_status, a.agent_name AS assigned
                       FROM eve_steps s JOIN user_tasks t ON t.task_id=s.task_id
                       LEFT JOIN task_assignments x ON x.task_id=t.task_id
                       LEFT JOIN ai_agents a ON a.agent_id=x.agent_id WHERE s.job=%s""", (job,))
        active = {step["step"]: step for step in cur.fetchall()}
    plan = row["plan"] or {}
    types = plan.get("steps", [])
    graph = plan.get("graph") or []
    steps = []
    for i, capability in enumerate(types):
        key = "single" if len(types) == 1 else graph[i]["id"] if graph else str(i)
        current = active.get(key, {})
        status = current.get("task_status", "waiting" if row["running"] else "queued")
        worker = current.get("worker") or current.get("assigned")
        if row["direct"]:
            status, worker = "running", "Master"
        elif status == "assigned":
            status = "running"
        elif status == "pending":
            status, worker = "queued", None
        steps.append({"id": key, "capability": capability, "worker": worker, "status": status})
    return {"request_id": job, "conversation_id": row["conversation_id"], "steps": steps,
            "execution_status": "running" if row["running"] else "queued"}


def expired():
    with transaction() as cur:
        cur.execute("""SELECT id,user_id FROM eve_jobs WHERE result IS NULL AND deadline<=now()
                       ORDER BY deadline LIMIT 16""")
        return cur.fetchall()


def cancel(job, user, *, timeout=False):
    """Serialize cancellation against dispatch, result checkpoints and completion."""
    with transaction() as cur:
        cur.execute("""SELECT conversation_id,result,deadline<=now() AS expired FROM eve_jobs
                       WHERE id=%s AND user_id=%s FOR UPDATE""", (job, user))
        row = cur.fetchone()
        if not row or row["result"] is not None:
            return (row and row["result"]), []
        if timeout and not row["expired"]:
            return None, []
        response = {"request_id": job, "conversation_id": row["conversation_id"],
                    "execution_status": "cancelled", "response": "Task cancelled."}
        if timeout:
            response.update(execution_status="timed_out", response="Task timed out. EVE stopped waiting for this job.")
        cur.execute("""SELECT step,attempt,worker FROM eve_steps
                       WHERE job=%s AND worker IS NOT NULL""", (job,))
        workers = cur.fetchall()
        cur.execute("""UPDATE user_tasks SET task_status=%s, updated_at=now()
                       WHERE task_id IN (SELECT task_id FROM eve_steps WHERE job=%s)
                       AND task_status IN ('pending','assigned')""", ("failed" if timeout else "cancelled", job))
        cur.execute("""INSERT INTO messages(conversation_id,role,content)
                       VALUES(%s,'assistant',%s)""", (row["conversation_id"], response["response"]))
        cur.execute("""UPDATE eve_jobs SET result=%s,request=NULL,owner=NULL,lease_until=NULL
                       WHERE id=%s""", (Json(response), job))
        cur.execute("DELETE FROM eve_steps WHERE job=%s", (job,))
        return response, workers


def submit(job, user, conversation, fingerprint, payload):
    with transaction() as cur:
        cur.execute("""INSERT INTO eve_jobs(id,user_id,conversation_id,fingerprint,request,deadline)
                       VALUES (%s,%s,%s,%s,%s,now()+%s * interval '1 second') ON CONFLICT DO NOTHING RETURNING id""",
                    (job, user, conversation, fingerprint, Json(payload), JOB_TIMEOUT))
        if cur.fetchone():
            cur.execute("""INSERT INTO messages(conversation_id,role,content)
                           VALUES (%s,'user',%s) RETURNING message_id""",
                        (conversation, payload["message"] or "[Attachment]"))
            cur.execute("UPDATE eve_jobs SET user_message=%s WHERE id=%s",
                        (cur.fetchone()["message_id"], job))


def claim():
    with transaction() as cur:
        cur.execute("""WITH candidate AS (
            SELECT id FROM eve_jobs WHERE result IS NULL
            AND deadline>now() AND (lease_until IS NULL OR lease_until < now())
            ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED
        ) UPDATE eve_jobs j SET owner=%s, lease_until=now()+interval '12 seconds'
          FROM candidate WHERE j.id=candidate.id RETURNING j.*""", (str(uuid.uuid4()),))
        return cur.fetchone()


def renew(job):
    with transaction() as cur:
        cur.execute("""UPDATE eve_jobs SET lease_until=now()+interval '12 seconds'
                       WHERE id=%s AND owner=%s AND deadline>now() AND result IS NULL""", (job["id"], job["owner"]))
        return cur.rowcount == 1


def verify(cur, job):
    cur.execute("""SELECT id FROM eve_jobs WHERE id=%s AND owner=%s AND result IS NULL
                   AND deadline>now() AND lease_until>now() FOR UPDATE""", (job["id"], job["owner"]))
    if not cur.fetchone():
        raise RuntimeError("Job lease lost")


def begin_direct(job):
    """Guard the direct model call, which has no worker receipt to query."""
    with transaction() as cur:
        verify(cur, job)
        cur.execute("""UPDATE eve_jobs SET request=request || '{"direct_started": true}'::jsonb
                       WHERE id=%s AND NOT (request ? 'direct_started')""", (job["id"],))
        return cur.rowcount == 1


def step_state(job, step, prompt, capability):
    with transaction() as cur:
        verify(cur, job)
        cur.execute("SELECT * FROM eve_steps WHERE job=%s AND step=%s", (job["id"], step))
        state = cur.fetchone()
        if state:
            return state
        cur.execute("""INSERT INTO user_tasks(user_id,task_desc,task_type,priority,task_status)
                       VALUES(%s,%s,%s,1,'pending') RETURNING task_id""",
                    (job["user_id"], prompt, capability))
        cur.execute("""INSERT INTO eve_steps(job,step,task_id) VALUES(%s,%s,%s) RETURNING *""",
                    (job["id"], step, cur.fetchone()["task_id"]))
        return cur.fetchone()


def dispatched(cur, job, step, worker):
    address = {k: worker[k] for k in ("host", "port", "agent_id", "agent_name")}
    verify(cur, job)
    cur.execute("""UPDATE eve_steps SET worker=%s WHERE job=%s AND step=%s
                   AND worker IS NULL AND result IS NULL""", (Json(address), job["id"], step))
    if cur.rowcount != 1:
        raise RuntimeError("Step already dispatched")


def checkpoint(cur, job, step, result, feedback):
    verify(cur, job)
    cur.execute("""UPDATE eve_steps SET result=%s, feedback=%s, worker=NULL,
                   attempt=attempt+1 WHERE job=%s AND step=%s""",
                (Json(result) if result else None, feedback, job["id"], step))


def finish(job, response):
    with transaction() as cur:
        verify(cur, job)
        cur.execute("""INSERT INTO messages(conversation_id,role,content,file_data)
                       VALUES(%s,'assistant',%s,%s) RETURNING message_id""",
                    (job["conversation_id"], response["response"],
                     json.dumps(response.get("files") or response["file"]) if response.get("file") else None))
        message_id = cur.fetchone()["message_id"]
        cur.execute("""UPDATE eve_jobs SET result=%s, request=NULL, owner=NULL, lease_until=NULL
                       WHERE id=%s""", (Json(response), job["id"]))
        cur.execute("DELETE FROM eve_steps WHERE job=%s", (job["id"],))
        return message_id


def release_stopped(agent_id):
    # A newer assignment may have arrived while the stop was in flight.
    with transaction() as cur:
        cur.execute("""UPDATE ai_agents SET status='idle' WHERE agent_id=%s AND status='busy'
                       AND NOT EXISTS (SELECT 1 FROM task_assignments x JOIN user_tasks t
                                       ON t.task_id=x.task_id WHERE x.agent_id=ai_agents.agent_id
                                       AND t.task_status='assigned')""", (agent_id,))


async def stop_workers(request_id, workers, headers):
    if workers:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            async def stop(step):
                worker = step["worker"]
                key = f"{request_id}.{step['step']}.{step['attempt']}"
                url = f"http://{worker['host']}:{worker['port']}/executions/{key}/cancel"
                try:
                    response = await client.post(url, headers=headers)
                    response.raise_for_status()
                    if response.json().get("idle"):
                        await asyncio.to_thread(release_stopped, worker["agent_id"])
                except (httpx.HTTPError, ValueError):
                    logging.warning("Worker stop unconfirmed for %s", key)

            await asyncio.gather(*(stop(step) for step in workers))
