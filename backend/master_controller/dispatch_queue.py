"""Bounded FIFO dispatch for the master controller's HTTP workers."""

import asyncio
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass


class DispatchUnavailable(Exception):
    """The queue was full or no eligible worker became available in time."""


@dataclass(eq=False)
class WaitingStep:
    task_id: int
    queued_at: float


class DispatchQueue:
    def __init__(self, max_waiting=100, poll_interval=1.0):
        self.max_waiting = max_waiting
        self.poll_interval = poll_interval
        self.waiting = {}
        self.running = {}
        self.changed = asyncio.Event()

    def notify(self):
        self.changed.set()
        self.changed = asyncio.Event()

    @asynccontextmanager
    async def reserve(self, task_id, capability, candidates, choose, timeout):
        if sum(map(len, self.waiting.values())) >= self.max_waiting:
            raise DispatchUnavailable("The worker queue is full")

        line = self.waiting.setdefault(capability, deque())
        step = WaitingStep(task_id, time.monotonic())
        line.append(step)
        worker = None
        try:
            try:
                async with asyncio.timeout(timeout):
                    while worker is None:
                        changed = self.changed
                        if line[0] is step:
                            available = await candidates()
                            eligible = [
                                agent for agent in available
                                if agent["status"] == "idle" and agent["agent_id"] not in self.running
                            ]
                            worker = choose(capability, eligible)
                            if worker is not None:
                                self.running[worker["agent_id"]] = (capability, task_id, worker["agent_name"])
                                line.popleft()
                                self.notify()
                                break
                        try:
                            await asyncio.wait_for(changed.wait(), self.poll_interval)
                        except TimeoutError:
                            continue
            except TimeoutError as exc:
                raise DispatchUnavailable(f"No {capability} worker became available in time") from exc
            yield worker
        finally:
            if step in line:
                line.remove(step)
            if not line and self.waiting.get(capability) is line:
                self.waiting.pop(capability)
            if worker is not None:
                self.running.pop(worker["agent_id"])
            self.notify()

    def get_queue_stats(self):
        now = time.monotonic()
        active = {
            name: {"capabilities": [capability], "status": "busy", "current_task": str(task_id)}
            for capability, task_id, name in self.running.values()
        }
        capabilities = set(self.waiting) | {capability for capability, _, _ in self.running.values()}
        waiting = sum(map(len, self.waiting.values()))
        return {
            "total": waiting,
            "processing": len(self.running),
            "total_waiting": waiting,
            "total_in_flight": len(self.running),
            "oldest_task_age": max(
                (now - steps[0].queued_at for steps in self.waiting.values() if steps), default=0
            ),
            "by_priority": {},
            "registered_capabilities": sorted(capabilities),
            "capability_queues": {
                cap: {"waiting": len(self.waiting.get(cap, ()))} for cap in sorted(capabilities)
            },
            "agents": active,
        }
