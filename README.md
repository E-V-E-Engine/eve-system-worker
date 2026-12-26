<p align="center">
  <img src="assets/eve-worker-banner.svg" alt="E.V.E. Worker — Distributed AI Execution Runtime" width="100%" />
</p>

<p align="center">
  <strong>Distributed execution nodes for the E.V.E. System.</strong><br/>
  Coding · Documentation · Analysis — auto-registering workers with SQLite receipt deduplication and checkpoint recovery.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11" />
  <img src="https://img.shields.io/badge/Workers-Coding%20%7C%20Docs%20%7C%20Analysis-00B4D8?style=flat-square" alt="Worker Roles" />
  <img src="https://img.shields.io/badge/Receipts-SQLite%20Durable-003B57?style=flat-square&logo=sqlite&logoColor=white" alt="SQLite Receipts" />
  <img src="https://img.shields.io/badge/Docker-Compose-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker Compose" />
  <img src="https://img.shields.io/badge/Master-eve--system--master-FF14A5?style=flat-square" alt="Master Repo" />
</p>

---

## ✨ Overview

**E.V.E. Worker (`eve-system-worker`)** runs specialized **Documentation**, **Coding**, or **Analysis** workers that plug into **[E.V.E. Master](https://github.com/E-V-E-Engine/eve-system-master)**. Each worker registers itself with the master controller, reports health, accepts authenticated tasks over HTTP, and records execution IDs in a local SQLite receipt store.

> **Lightweight by design:** The master owns the PostgreSQL queue and deadlines — a worker-only machine needs **no database password** and **no browser session secret**.

---

## 🤖 Worker Roles

| Role | `EVE_WORKERS` Value | Docker Service | Port | Capabilities |
| :--- | :--- | :--- | :---: | :--- |
| **Documentation** *(default)* | `documentation` | `doc-worker` | `5002` | Technical writing, reports, guides, **PDF & DOCX** generation |
| **Coding** | `coding` | `coding-worker` | `5001` | Code generation, debugging, algorithms, multimodal vision |
| **Analysis** | `analysis` | `analysis-worker` | `5003` | Multi-step reasoning, evaluations, comparisons, research |

<details>
<summary><b>📄 Documentation Worker (`:5002`)</b></summary>

- Default worker profile when launching via Docker Compose or `start_worker.bat`.
- Produces downloadable **PDF** and **DOCX** deliverables with smart document naming.
- Parses attached source files (`.pdf`, `.docx`, `.txt`) before responding.

</details>

<details>
<summary><b>💻 Coding Worker (`:5001`)</b></summary>

- Generates, debugs, and refactors code across languages.
- Supports multimodal image inspection when `GROQ_VISION_MODEL` is configured.
- Records execution receipts to prevent duplicate side effects across retries.

</details>

<details>
<summary><b>🔬 Analysis Worker (`:5003`)</b></summary>

- Handles structured analysis, research synthesis, and multi-step reasoning.
- Parses uploaded documents and reports structured results back to the master.
- Supports checkpoint resumption for interrupted multi-step work.

</details>

---

## 🏗️ How Workers Connect

```mermaid
flowchart LR
    M["E.V.E. Master (:8001)<br/>Queue & Deadlines"]
    D["Docs Worker (:5002)<br/>doc-worker"]
    C["Coding Worker (:5001)<br/>coding-worker"]
    A["Analysis Worker (:5003)<br/>analysis-worker"]
    RD[("SQLite Receipts<br/>backend/.receipts")]
    RC[("SQLite Receipts<br/>backend/.receipts")]
    RA[("SQLite Receipts<br/>backend/.receipts")]

    D -- "register & health" --> M
    C -- "register & health" --> M
    A -- "register & health" --> M
    M -- "X-Internal-Key task" --> D & C & A
    D --> RD
    C --> RC
    A --> RA
```

The worker's `/health` endpoint reports a non-null `agent_id` once registration with the master succeeds.

---

## 🔌 Connect to a Master

1. **Start the master** and allow the worker to reach port **`8001`**.
   - If the master runs in Docker on another host, change its default loopback binding to the trusted LAN interface.
2. **Create `backend/.env`** by copying [`backend/.env.example`](backend/.env.example) (preserve existing values on upgrades):
   - Set `INTERNAL_API_KEY` to the same **rotated** value configured on the master.
   - Set `GROQ_API_KEY` for model calls (requests may incur provider charges).
   - *(Optional)* Set `GROQ_VISION_MODEL` to enable sending images to a vision-capable model.
3. **Configure networking addresses:**

| Variable | Purpose |
| :--- | :--- |
| `MASTER_HOST` | Reachable address of the master (use `host.docker.internal` for a Docker worker talking to a native master on the same host) |
| `WORKER_HOST` | This machine's address as seen from the master |
| `EVE_MASTER_URL` | Override when the master sits behind a reverse proxy |
| `EVE_BIND_ADDRESS` | Trusted LAN interface to bind on; restrict inbound traffic to the master only |
| `EVE_WORKERS` | Single role or comma-separated list (`documentation`, `coding`, `analysis`) |

> **Security:** Always run remote workers over a private network or encrypted tunnel, and restrict incoming traffic to the master node.

4. **Launch using Docker Compose or Python 3.11 below**, then open the master's chat UI in your browser.

---

## 🚀 Launch Methods

### Option 1 — Docker Compose *(Recommended)*

From the repository root, build the shared worker image and start the default **documentation** worker:

```bash
docker compose --env-file backend/.env -f docker-compose.worker.yml build doc-worker
docker compose --env-file backend/.env -f docker-compose.worker.yml up -d --wait
```

- **Start all three workers:** add `--profile all` before `up`.
- **Start a specific worker:** append its service name (`doc-worker`, `coding-worker`, or `analysis-worker`) after `--wait` once the image is built.
- **Windows quick start:** run `start_worker.bat` to launch the documentation worker. Set `EVE_FRONTEND_URL` in your shell to open the master's chat automatically.

### Option 2 — Python 3.11 (Native)

Create and activate a virtual environment, set `EVE_WORKERS`, and launch from the repository root:

```bash
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
python -m pip install -r backend/requirements.txt
python backend/start_system.py
```

---

## 🛡️ Recovery, Receipts & Testing

- **Persist receipts across restarts:** keep the `worker-receipts` Docker volume or native `backend/.receipts` directory. Deleting it removes duplicate-execution protection.
- **Safe checkpointing:** workers reuse saved results and resume at safe checkpoints after restarts. If a provider's outcome is unknown, review the task before retrying. Cancellation cannot undo external side effects.

### Run the Test Suite

```bash
python -B -m unittest discover -s backend/tests -v
```

- Provide test-only `GROQ_API_KEY` and `INTERNAL_API_KEY` values.
- Set `EVE_TEST_PG_BIN` to your PostgreSQL `bin` directory to include the disposable crash test (model responses are simulated).
- [CI workflow](.github/workflows/ci.yml) builds the companion frontend, verifies browser recovery, starts all three Docker workers against the pinned merged master, and checks cancellation after container recreation.

---

## 📁 Project Structure

```text
eve-system-worker/
├── assets/
│   └── eve-worker-banner.svg     # Vector hero banner
├── backend/
│   ├── start_system.py           # Worker process launcher
│   ├── Dockerfile.worker         # Shared worker container image
│   ├── requirements.txt
│   ├── .env.example              # Environment template
│   ├── workers/
│   │   ├── worker_base.py        # Registration, heartbeats & hardware telemetry
│   │   ├── coding_worker.py      # :5001 — Coding & debugging
│   │   ├── doc_worker.py         # :5002 — Documentation (default)
│   │   ├── analysis_worker.py    # :5003 — Analysis & reasoning
│   │   ├── prepared_worker.py    # Shared execution lifecycle
│   │   ├── receipts.py           # SQLite durable receipt store
│   │   ├── document_parser.py    # PDF / DOCX / TXT parsing
│   │   ├── file_generator.py     # PDF / DOCX output generation
│   │   ├── image_analyzer.py     # Image inspection helpers
│   │   └── vision_request.py     # Multimodal payload handling
│   ├── core/                     # Shared config & runtime helpers
│   └── tests/                    # Unit & crash-recovery tests
├── docker-compose.worker.yml     # Single or --profile all worker deployment
├── start_worker.bat              # Windows one-click documentation worker launcher
└── .github/workflows/ci.yml      # Integration CI against pinned master
```

---

<p align="center">
  Part of the <strong>E.V.E. Engine</strong> organization · Companion repo: <a href="https://github.com/E-V-E-Engine/eve-system-master">eve-system-master</a>
</p>
