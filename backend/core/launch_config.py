"""Select the EVE processes to start on this machine."""

WORKER_SCRIPTS = {
    "analysis": ("Analysis Worker", "workers/analysis_worker.py"),
    "coding": ("Coding Worker", "workers/coding_worker.py"),
    "documentation": ("Documentation Worker", "workers/doc_worker.py"),
}


def launch_targets(env, master_port):
    role = env.get("EVE_ROLE", "worker").strip().lower()
    if role not in {"master", "worker", "all"}:
        raise ValueError("EVE_ROLE must be master, worker, or all")

    masters = [(env.get("MASTER_ID", "master-1"), master_port)] if role != "worker" else []
    defaults = {"master": "", "worker": "documentation", "all": ",".join(WORKER_SCRIPTS)}
    names = list(dict.fromkeys(
        name.strip().lower() for name in env.get("EVE_WORKERS", defaults[role]).split(",")
        if name.strip()
    ))
    for name in names:
        if name not in WORKER_SCRIPTS:
            raise ValueError(f"Unknown EVE_WORKERS entry: {name}")
    if not masters and not names:
        raise ValueError("Worker mode requires at least one worker")
    return masters, [WORKER_SCRIPTS[name] for name in names]
