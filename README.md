# E.V.E. System 🤖

> **Execution Versatility Engine** — AI-powered multi-worker system with distributed task processing

## Architecture

<img src="./frontend/public/sysarc.png" height="400px" width="50
0px">



- **FastAPI Backend** — Auth, routing, user management, smart master discovery (Port 8000)
- **Master Controller** — AI task planning, context memory, worker coordination (Port 8001 active, 8002 standby)
- **Coding Worker** — Code generation, debugging, algorithms (Port 5001)
- **Documentation Worker** — Technical writing, PDF/DOCX generation (Port 5002)
- **Analysis Worker** — Logical reasoning, data analysis, image generation (Port 5003)

## Prerequisites

- **Python 3.10+**
- **Node.js 18+**
- **PostgreSQL** database (local or Aiven cloud)
- **Ollama Desktop App** — [Download here](https://ollama.com/download) (must be running in background for cloud models)
- **API Keys** (add to `backend/.env`):
  - `GROQ_API_KEY` — [console.groq.com](https://console.groq.com) (primary LLM for master + worker fallback)
  - `CEREBRAS_API_KEY` — [cerebras.ai](https://cerebras.ai) (master AI fallback)
  - `OLLAMA_API_KEY` — [ollama.com](https://ollama.com) (primary LLM for workers — cloud models)
  - `POLLINATIONS_API_KEY` — for image generation
  - `NVIDIA_API_KEY` — optional NVIDIA fallback for coding

## How To Run

### Frontend

```bash
cd frontend
npm i
npm run dev
```

### Backend

```bash
cd backend
python -m venv venv
```

Activate the virtual environment:

```bash
# Windows
venv\Scripts\activate

# Linux/Mac
source venv/bin/activate
```

Install dependencies and start:

```bash
pip install -r requirements.txt
uvicorn main:app --reload
```

## Using Docker:
```bash
   docker compose -f docker-compose.worker.yml build
   docker compose -f docker-compose.worker.yml up -d
   docker ps
```




### LAN Deployment (Multi-Device)

To run the master/backend on one machine and access it from others on your network:

1. **Backend Machine**: Find your local IPv4 address. Run the backend normally (`python start_system.py`). It binds to `0.0.0.0` automatically.
2. **Frontend Machine (or other devices)**: Create a `.env` file in the `frontend/` directory and set the API URL to the backend machine's IP:
   ```env
   VITE_API_URL=http://<BACKEND_IP>:8000
   ```
3. Run the frontend (`npm run dev -- --host`) to allow external network access to the React app.

### Ollama

Make sure the **Ollama desktop app** is running in your system tray before starting the backend. The app proxies requests to cloud models — without it, workers fall back to Groq.

## AI Model Stack

| Worker | Primary (Ollama Cloud) | Fallback 1 (Groq) | Fallback 2 |
|---|---|---|---|
| Coding | `kimi-k2.5:cloud` | `llama-3.3-70b-versatile` | NVIDIA `kimi-k2-instruct` |
| Documentation | `gemma3:27b-cloud` | `llama-3.3-70b-versatile` | — |
| Analysis | `qwen3-next` | `llama-3.3-70b-versatile` | — |
| **Master Router** | — | **`groq/compound`** | **Cerebras `gpt-oss-120b`** |

## Key Features

- ✅ Multi-worker task routing with AI-powered planning
- ✅ Conversation memory with thread-level context tracking
- ✅ **LAN Deployment Ready** — supports distributed processing across multiple machines on a Local Area Network.
- ✅ **Multi-master failover** — standby master auto-promotes if active dies
- ✅ **Smart master discovery** — backend auto-routes to the active master via DB
- ✅ **Master AI fallback** — Groq → Cerebras cascade for routing & direct answers
- ✅ **Frontend Kill Switch** — safely and instantly terminate the entire backend system directly from the UI.
- ✅ PDF/DOCX document generation
- ✅ Image generation (Pollinations API)
- ✅ File upload and analysis
- ✅ Response caching with intelligent invalidation
- ✅ Worker hardware monitoring (CPU, RAM, temperature)
- ✅ JWT cookie-based authentication
- ✅ Persistent file storage (survives restarts)
- ✅ Internal API key security between services

## Technologies

- **Backend**: Python, FastAPI, Uvicorn
- **Frontend**: React, Vite, TailwindCSS
- **Database**: PostgreSQL (Aiven Cloud)
- **AI/LLM**: Ollama Cloud, Groq, Cerebras, NVIDIA, Pollinations
- **Architecture**: Microservices, Master-Worker Pattern, Multi-Master Failover

---

**Note**: This system is part of an ongoing research/development project. Features and architecture may change.
