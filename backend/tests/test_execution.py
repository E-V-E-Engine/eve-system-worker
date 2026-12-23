"""Regression tests for EVE's scheduling and result validation."""

import asyncio
import base64
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "master_controller"))

from artifact_validation import validated_artifact
from core.launch_config import launch_targets
from dispatch_queue import DispatchQueue, DispatchUnavailable
from execution_graph import parse_steps, run_steps


def worker(worker_id, status="idle"):
    return {"agent_id": worker_id, "agent_name": f"worker-{worker_id}", "status": status}


def choose(_, available):
    return available[0] if available else None


def graph_entry(step_id, capability, dependencies=()):
    return {"id": step_id, "type": capability, "prompt": step_id, "depends_on": list(dependencies)}


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_fifo_and_capacity_across_capabilities(self):
        queue = DispatchQueue(poll_interval=0.01)
        claimed = []

        async def candidates():
            return [worker(1)]

        async def take(task_id, capability):
            async with queue.reserve(task_id, capability, candidates, choose, 1):
                claimed.append(task_id)

        async with queue.reserve(1, "coding", candidates, choose, 1):
            first = asyncio.create_task(take(2, "analysis"))
            second = asyncio.create_task(take(3, "analysis"))
            await asyncio.sleep(0.02)
            self.assertEqual(claimed, [])
            self.assertEqual(queue.get_queue_stats()["total_waiting"], 2)
            self.assertEqual(queue.get_queue_stats()["total_in_flight"], 1)
        await asyncio.gather(first, second)
        self.assertEqual(claimed, [2, 3])
        self.assertEqual(queue.get_queue_stats()["total_in_flight"], 0)

    async def test_timeout_and_cancel_remove_waiting_steps(self):
        queue = DispatchQueue(max_waiting=1, poll_interval=0.01)

        async def candidates():
            return [worker(1, "busy")]

        async def take():
            async with queue.reserve(1, "coding", candidates, choose, 0.05):
                self.fail("A busy worker was reserved")

        waiter = asyncio.create_task(take())
        await asyncio.sleep(0)
        with self.assertRaisesRegex(DispatchUnavailable, "queue is full"):
            await take()
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertEqual(queue.get_queue_stats()["total_waiting"], 0)
        with self.assertRaisesRegex(DispatchUnavailable, "available in time"):
            await take()
        self.assertEqual(queue.get_queue_stats()["total_waiting"], 0)


class GraphTests(unittest.IsolatedAsyncioTestCase):
    async def test_dependencies_wait_for_both_parallel_prerequisites(self):
        graph = parse_steps([
            graph_entry("report", "doc", ("notes", "code")),
            graph_entry("notes", "analysis"),
            graph_entry("code", "coding"),
        ], {"doc", "analysis", "coding"})
        started = set()
        both_started = asyncio.Event()

        async def execute(step, inputs):
            if step.id == "report":
                self.assertEqual(inputs, {"notes": "notes", "code": "code"})
            else:
                started.add(step.id)
                if len(started) == 2:
                    both_started.set()
                await asyncio.wait_for(both_started.wait(), 0.5)
            return step.id, {"validation_passed": True}

        results = await run_steps(graph, execute)
        self.assertEqual([output for output, _ in results], ["report", "notes", "code"])

    async def test_failed_prerequisite_blocks_only_its_dependents(self):
        graph = parse_steps([
            graph_entry("failed", "coding"),
            graph_entry("blocked", "coding", ("failed",)),
            graph_entry("independent", "coding"),
        ], {"coding"})

        async def execute(step, _):
            self.assertNotEqual(step.id, "blocked")
            return step.id, {"validation_passed": step.id != "failed"}

        results = await run_steps(graph, execute)
        self.assertEqual([result["validation_passed"] for _, result in results], [False, False, True])

    def test_invalid_graphs_are_rejected(self):
        for graph, message in [
            ([graph_entry("a", "coding", ("a",))], "cycle"),
            ([graph_entry("a", "coding", ("missing",))], "Unknown dependency"),
            ([graph_entry("a", "coding"), graph_entry("a", "coding")], "Duplicate"),
        ]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                parse_steps(graph, {"coding"})


class ValidationAndStartupTests(unittest.TestCase):
    def test_rejects_empty_and_invalid_artifacts(self):
        file = {"filename": "demo.pdf", "content": "", "mime_type": "application/pdf"}
        for content in ("", "not base64!", base64.b64encode(b"plain text").decode()):
            with self.subTest(content=content):
                self.assertIsNone(validated_artifact({**file, "content": content}))
        valid = {**file, "content": base64.b64encode(b"%PDF-1.4\n").decode()}
        self.assertEqual(validated_artifact(valid), valid)
        self.assertIsNone(validated_artifact({**valid, "filename": "../demo.pdf"}))

    def test_preserves_worker_default_and_enables_explicit_master(self):
        self.assertEqual(launch_targets({}, 8001)[0], [])
        self.assertEqual(len(launch_targets({}, 8001)[1]), 1)
        self.assertEqual(launch_targets({"EVE_ROLE": "master"}, 8100), ([("master-1", 8100)], []))
        self.assertEqual(len(launch_targets({"EVE_ROLE": "all"}, 8001)[1]), 3)
        with self.assertRaises(ValueError):
            launch_targets({"EVE_WORKERS": "unknown"}, 8001)
