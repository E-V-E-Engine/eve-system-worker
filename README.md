# EVE worker

Run a documentation, coding or analysis worker for [EVE master](https://github.com/E-V-E-Engine/eve-system-master). The default is the documentation worker. Each worker registers with the master, reports health, accepts authenticated tasks and records execution IDs in SQLite. The master owns the queue and deadlines. A worker-only installation needs no database password or browser session secret.

## Connect to a master

1. Start the master. Allow the worker to reach port 8001. If the master uses Docker, its default loopback binding must be changed to the trusted LAN interface for remote workers.
2. Copy [backend/.env.example](backend/.env.example) to `backend/.env` on a fresh checkout. Preserve existing settings on upgrades. Set INTERNAL_API_KEY to the same **rotated** value as the master. Set GROQ_API_KEY for model calls. GROQ_VISION_MODEL is optional and enables sending images to that model. Provider requests may incur charges.
3. Set MASTER_HOST to the master's reachable address and WORKER_HOST to this machine's address as seen from the master. Set EVE_MASTER_URL if the master uses a reverse proxy. For a Docker worker connecting to a native master on the same host, use host.docker.internal for MASTER_HOST. For LAN workers, set EVE_BIND_ADDRESS to the trusted worker interface and restrict incoming traffic to the master. Use a private network or encrypted tunnel.
4. Use one launch method below. Open the master's chat in your browser to submit work. The worker's health endpoint reports a non-null agent_id once registration succeeds.

| Role | Python EVE_WORKERS value | Docker service | Port |
| --- | --- | --- | --- |
| Documentation | documentation | doc-worker | 5002 |
| Coding | coding | coding-worker | 5001 |
| Analysis | analysis | analysis-worker | 5003 |

## Docker Compose

From the repository root, build the shared worker image and start the default documentation service.

~~~sh
docker compose --env-file backend/.env -f docker-compose.worker.yml build doc-worker
docker compose --env-file backend/.env -f docker-compose.worker.yml up -d --wait
~~~

To start all three, add `--profile all` before `up`. To start only one service, append its name after `--wait` once the image is built. Windows users can launch documentation with `start_worker.bat`. Set EVE_FRONTEND_URL in the shell to open the master's chat automatically.

## Python 3.11

Create and activate a virtual environment, then run the following commands from the repository root. Set EVE_WORKERS to one role or a comma-separated list.

~~~sh
python -m pip install -r backend/requirements.txt
python backend/start_system.py
~~~

## Recovery and testing

Keep the worker-receipts Docker volume or native backend/.receipts directory across restarts. Losing it removes duplicate protection. Workers reuse saved results and resume at safe checkpoints. If a provider's outcome is unknown, review the task before retrying. Cancellation cannot undo external side effects.

Run `python -B -m unittest discover -s backend/tests -v` with test-only GROQ_API_KEY and INTERNAL_API_KEY values. Set EVE_TEST_PG_BIN to the PostgreSQL bin directory for the disposable crash test. Model responses are simulated. The [workflow](.github/workflows/ci.yml) also builds the companion frontend, checks browser recovery, starts the three Docker workers against a pinned merged master and checks cancellation after container recreation.
