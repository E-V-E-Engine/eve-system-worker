"""
Master Failover System for E.V.E.
Implements leader election and automatic failover between multiple masters.

FIXED:
- Import paths corrected from 'backend.core.database/config' to 'core.database/config'
- elect_leader(): removed unreachable duplicate code block after the first return
"""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Optional

from core.database import (
    register_master,
    update_master_heartbeat,
    set_active_master,
    get_active_master,
    get_all_masters
)
from core.config import (
    MASTER_ID,
    MASTER_HEARTBEAT_INTERVAL,
    MASTER_TIMEOUT,
    ENABLE_MASTER_FAILOVER
)


# =============================================================================
# MASTER STATE CLASS
# =============================================================================

class MasterState:
    """
    Tracks the state of THIS master instance.

    Each master has:
    - master_id: Unique identifier (master-1, master-2, master-3)
    - is_active: Am I the one making decisions?
    - last_heartbeat: When did I last check in?
    """

    def __init__(self, master_id: str, host: str = "localhost", port: int = 8001):
        self.master_id = master_id
        self.is_active = False
        self.last_heartbeat = None

        if not register_master(master_id, host, port):
            raise RuntimeError("Master registration failed")
        self.send_heartbeat()  # Immediate heartbeat to avoid startup timeout
        print(f"🎯 Master {master_id} initialized and registered ({host}:{port})")

    def become_active(self):
        """Promote this master to ACTIVE — it will now handle all requests."""
        set_active_master(self.master_id)
        self.is_active = True
        print(f"\n{'='*60}")
        print(f"👑 {self.master_id} is now ACTIVE")
        print(f"   This master will process all requests")
        print(f"{'='*60}\n")

    def become_standby(self):
        """Demote to STANDBY — another master is active, we only monitor."""
        self.is_active = False
        print(f"⏸️  {self.master_id} is now STANDBY (monitoring only)")

    def send_heartbeat(self):
        """Send heartbeat to database — 'I'm alive!'"""
        try:
            update_master_heartbeat(self.master_id)
            self.last_heartbeat = datetime.now(timezone.utc)
        except Exception as e:
            print(f"❌ Failed to send heartbeat: {e}")


# =============================================================================
# LEADER ELECTION ALGORITHM
# =============================================================================

def _parse_heartbeat(ts_str: str) -> Optional[datetime]:
    """Safely parse ISO heartbeat timestamp, always returning UTC-aware datetime."""
    try:
        if 'T' in ts_str:
            return datetime.fromisoformat(ts_str.replace('Z', '+00:00'))
        else:
            return datetime.fromisoformat(ts_str).replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def elect_leader() -> str:
    """
    Decide which master should be active.

    Election Rules:
    1. If the current active master is still sending heartbeats → keep it
    2. If the active master is dead → elect new leader
    3. New leader = master with the lowest ID among alive masters
       (master-1 has priority over master-2, etc.)

    Returns: master_id that should be active
    """
    all_masters = get_all_masters()

    if not all_masters:
        return MASTER_ID  # No peers known — elect self

    now = datetime.now(timezone.utc)

    # Step 1: Check if there is already a living active master
    for master in all_masters:
        if not master.get('active'):
            continue

        last_beat = _parse_heartbeat(master.get('last_heartbeat', ''))
        if last_beat is None:
            continue

        seconds_since = (now - last_beat).total_seconds()
        if seconds_since < MASTER_TIMEOUT:
            # Active master is alive — keep it
            return master['master_id']
        else:
            print(f"💀 Active master {master['master_id']} appears DEAD "
                  f"({seconds_since:.1f}s since last heartbeat, timeout={MASTER_TIMEOUT}s)")

    # Step 2: Active master is dead (or none). Find all alive masters.
    alive_masters = []
    for master in all_masters:
        last_beat = _parse_heartbeat(master.get('last_heartbeat', ''))
        if last_beat is None:
            continue

        seconds_since = (now - last_beat).total_seconds()
        if seconds_since < MASTER_TIMEOUT:
            alive_masters.append(master['master_id'])
            print(f"✅ {master['master_id']} is alive (heartbeat {seconds_since:.1f}s ago)")

    # Step 3: Elect the alive master with the lowest ID
    if alive_masters:
        alive_masters.sort()
        elected = alive_masters[0]
        print(f"🗳️  Elected {elected} as new leader from {len(alive_masters)} alive master(s)")
        return elected

    # Step 4: No alive peers found — elect self to prevent total stall
    print(f"⚠️  No alive masters found in database — electing self: {MASTER_ID}")
    return MASTER_ID


# =============================================================================
# FAILOVER MONITOR (runs forever in background)
# =============================================================================

async def failover_monitor(master_state: MasterState):
    """
    Background task that continuously monitors for failover events.

    Loop:
    1. Send own heartbeat
    2. Run leader election
    3. Promote or demote self as needed
    4. Sleep, repeat

    All blocking DB calls are wrapped in asyncio.to_thread so they don't
    stall the event loop (which would delay /process_message responses).
    """
    if not ENABLE_MASTER_FAILOVER:
        print("\u2139\ufe0f  Master failover DISABLED — running in single-master mode")
        master_state.become_active()

        # Still send heartbeats so the database record stays fresh
        while True:
            try:
                await asyncio.to_thread(master_state.send_heartbeat)
            except Exception as e:
                print(f"\u26a0\ufe0f  Heartbeat error: {e}")
            await asyncio.sleep(MASTER_HEARTBEAT_INTERVAL)
        return  # unreachable but explicit

    print(f"🔍 Failover monitor started for {master_state.master_id}")
    print(f"   Heartbeat interval: {MASTER_HEARTBEAT_INTERVAL}s")
    print(f"   Master timeout:     {MASTER_TIMEOUT}s")

    while True:
        try:
            # Run blocking DB calls in a thread pool so the event loop stays free
            await asyncio.to_thread(master_state.send_heartbeat)

            elected_leader = await asyncio.to_thread(elect_leader)

            if elected_leader == master_state.master_id:
                if not master_state.is_active:
                    print(f"\n\U0001f6a8 FAILOVER EVENT!")
                    print(f"   {master_state.master_id} taking over as active master")
                    await asyncio.to_thread(master_state.become_active)
            else:
                if master_state.is_active:
                    print(f"\n\u26a0\ufe0f  {master_state.master_id} stepping down — {elected_leader} is now leader")
                    master_state.become_standby()

            await asyncio.sleep(MASTER_HEARTBEAT_INTERVAL)

        except asyncio.CancelledError:
            print(f"\U0001f6d1 Failover monitor stopped for {master_state.master_id}")
            raise
        except Exception as e:
            print(f"\u274c Failover monitor error: {e}")
            await asyncio.sleep(MASTER_HEARTBEAT_INTERVAL)


# =============================================================================
# REQUEST GATE
# =============================================================================

def should_process_request(master_state: MasterState) -> bool:
    """
    Returns True if THIS master should handle incoming requests.
    - Failover disabled → always True (single-master mode)
    - Failover enabled  → only if this master is currently ACTIVE
    """
    if not ENABLE_MASTER_FAILOVER:
        return True
    return master_state.is_active


# =============================================================================
# STATUS REPORTING
# =============================================================================

def get_master_status() -> dict:
    """Return current cluster status — useful for monitoring and debugging."""
    all_masters = get_all_masters()
    active = get_active_master()

    return {
        "total_masters": len(all_masters),
        "active_master": active,
        "all_masters": all_masters,
        "failover_enabled": ENABLE_MASTER_FAILOVER,
        "current_master": MASTER_ID
    }


# =============================================================================
# MANUAL TESTING
# =============================================================================

if __name__ == "__main__":
    import sys

    test_master_id = sys.argv[1] if len(sys.argv) > 1 else "master-1"
    print(f"Testing failover as {test_master_id}")
    print("Press Ctrl+C to stop\n")

    state = MasterState(test_master_id)
    try:
        asyncio.run(failover_monitor(state))
    except KeyboardInterrupt:
        print(f"\n{test_master_id} stopped")
