"""
E.V.E. Master Controller Configuration - FINAL PRODUCTION
Real Workers: Image Generation, Documentation, Coding
Always route to best worker (multithreading enabled)
"""

import os
from dotenv import load_dotenv
from pathlib import Path
import sys

# Load .env from backend root directory
_backend_root = Path(__file__).resolve().parent.parent
_env_file = _backend_root / ".env"

load_dotenv(_env_file)

sys.stdout.reconfigure(encoding='utf-8')



SECRET_KEY = os.getenv("SECRET_KEY", "").strip()
if not SECRET_KEY:
    if os.getenv("ENV", "development") != "development":
        raise RuntimeError("Set SECRET_KEY before starting EVE")
    import secrets
    SECRET_KEY = secrets.token_urlsafe(48)
    print("Development session key generated. Set SECRET_KEY to keep sessions across restarts.")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24  # 24 hours

# Internal API key for master ↔ backend ↔ worker communication
# If set, all internal HTTP calls must include X-Internal-Key header
INTERNAL_API_KEY = os.getenv("INTERNAL_API_KEY", "")


# =============================================================================
# MASTER CONTROLLER SETTINGS
# =============================================================================

MASTER_HOST = "0.0.0.0"
MASTER_PORT = int(os.getenv("MASTER_PORT", 8001))
MASTER_ID = os.getenv("MASTER_ID", "master-1")

MASTER_HEARTBEAT_INTERVAL = 15  # Reduced from 3s → saves ~8 DB writes/min per master
MASTER_TIMEOUT = 45             # Increased proportionally (3× heartbeat interval)
WORKER_HEARTBEAT_INTERVAL = 15
WORKER_TIMEOUT = 45
HEALTH_CHECK_INTERVAL = 15

# =============================================================================
# AI MODEL CONFIGURATION - GROQ (groq/compound)
# =============================================================================

AI_PROVIDER = "groq"
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_API_KEY_2 = os.getenv("GROQ_API_KEY_2", "")  # backup key — used when primary hits rate limit
CEREBRAS_API_KEY = os.getenv("CEREBRAS_API_KEY", "")
MASTER_AI_MODEL = "compound"  # Best for intelligent routing (displayed as groq/compound)

AI_MAX_TOKENS = 1000
AI_TEMPERATURE = 0.7
AI_TIMEOUT = 30

# =============================================================================
# DATABASE CONFIGURATION
# =============================================================================

DB_TYPE = os.getenv("DB_TYPE", "postgresql")
APP_ENV = os.getenv("ENV", "development")

# Get absolute path to SSL certificate from backend root
_ssl_cert_path = os.path.join(_backend_root, os.getenv("DB_SSL_CA", "ca.pem"))

if APP_ENV == "development":
    DB_CONFIG = {
        "host": os.getenv("DEV_DB_HOST", "localhost"),
        "port": int(os.getenv("DEV_DB_PORT", 5432)),
        "user": os.getenv("DEV_DB_USER", "postgres"),
        "password": os.getenv("DEV_DB_PASSWORD", "hello"),
        "database": os.getenv("DEV_DB_NAME", "eve_db"),
        "sslmode": "disable"
    }
else:
    DB_CONFIG = {
        "host": os.getenv("DB_HOST"),
        "port": int(os.getenv("DB_PORT", 5432)),
        "user": os.getenv("DB_USER"),
        "password": os.getenv("DB_PASSWORD"),
        "database": os.getenv("DB_NAME", "defaultdb"),
        "sslmode": "require",
        "sslrootcert": _ssl_cert_path
    }

# =============================================================================
# CONTEXT ENGINE SETTINGS
# =============================================================================

MAX_CONTEXT_MESSAGES = 10
CONTEXT_RELEVANCE_THRESHOLD = 0.7

REFERENCE_KEYWORDS = [
    "that", "this", "it", "those", "them",
    "earlier", "before", "previous", "above",
    "continue", "also", "additionally", "same",
    "the code", "the document", "the text", "the image",
    "my previous", "last time", "from earlier",
    "what you said", "as mentioned", "you showed"
]

# =============================================================================
# WORKER SPECIALIZATIONS - YOUR REAL WORKERS
# =============================================================================

# Note: AI-based routing is used instead of keyword matching.
# Worker types: coding, documentation, analysis, general, image_generation

# =============================================================================
# FEATURE FLAGS
# =============================================================================

ENABLE_AI_ROUTING = True                # Use groq/compound for routing
ENABLE_CONTEXT_ENGINE = True            # Detect conversation continuity
ENABLE_MASTER_FAILOVER = True           # Multi-master support
ENABLE_WARMUP = True                    # Generate initial performance data
ENABLE_PERFORMANCE_TRACKING = True      # Learn from worker performance

# =============================================================================
# WARM-UP CONFIGURATION
# =============================================================================

WARMUP_ENABLED = True
WARMUP_TASKS_PER_TYPE = 3

WARMUP_TEST_TASKS = {
    "coding": [
        "Write a Python function to reverse a string",
        "Create a function to check if a number is prime",
        "Implement binary search algorithm"
    ],
    "documentation": [
        "Write a user guide for a todo app",
        "Create API documentation for a REST endpoint",
        "Write installation instructions for a Python package"
    ],
    "image_generation": [
        "Generate an image of a sunset over mountains",
        "Create a logo for a tech startup",
        "Design an icon for a mobile app"
    ]
}

# =============================================================================
# LOGGING
# =============================================================================

LOG_LEVEL = "INFO"
LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"

# =============================================================================
# STARTUP MESSAGE
# =============================================================================

print("\n" + "="*60)
print("✅ CONFIGURATION LOADED")
print("="*60)
print(f"Master: {MASTER_ID}  |  AI: {AI_PROVIDER}/{MASTER_AI_MODEL}  |  DB: {DB_TYPE}")

if DB_TYPE == "postgresql":
    host = DB_CONFIG.get('host', 'N/A')
    port = DB_CONFIG.get('port', 'N/A')
    db = DB_CONFIG.get('database', 'N/A')
    print(f"PostgreSQL: {host}:{port}/{db} (SSL: {DB_CONFIG.get('sslmode', 'N/A')})")

if not GROQ_API_KEY:
    raise ValueError("CRITICAL ERROR: GROQ_API_KEY is missing in .env. The system cannot run without it.")
else:
    print("✅ Groq API key configured")
print("="*60 + "\n")
