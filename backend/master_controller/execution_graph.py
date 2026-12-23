"""Validate a plan and run its independent steps concurrently."""

import asyncio
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    id: str
    capability: str
    prompt: str
    dependencies: tuple[str, ...] = ()


def parse_steps(raw_steps, capabilities):
    if not isinstance(raw_steps, list) or not 1 <= len(raw_steps) <= 3:
        raise ValueError("A plan must have one to three steps")

    steps = []
    for raw in raw_steps:
        if not isinstance(raw, dict):
            raise ValueError("Expected a step object")
        step_id = raw.get("id")
        capability = raw.get("type")
        prompt = raw.get("prompt")
        dependencies = raw.get("depends_on", [])
        if (
            not isinstance(step_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", step_id)
            or not isinstance(capability, str) or capability not in capabilities
            or not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4000
            or not isinstance(dependencies, list)
            or any(not isinstance(dep, str) for dep in dependencies)
            or len(dependencies) != len(set(dependencies))
        ):
            raise ValueError("Invalid step")
        steps.append(Step(step_id, capability, prompt.strip(), tuple(dependencies)))

    remaining = {step.id: set(step.dependencies) for step in steps}
    if len(remaining) != len(steps):
        raise ValueError("Duplicate step ID")
    if any(not deps <= remaining.keys() for deps in remaining.values()):
        raise ValueError("Unknown dependency")
    while remaining:
        ready = {step_id for step_id, deps in remaining.items() if not deps}
        if not ready:
            raise ValueError("Dependency cycle")
        remaining = {step_id: deps - ready for step_id, deps in remaining.items() if step_id not in ready}
    return steps


async def run_steps(steps, execute):
    """Return results in plan order. A failed prerequisite blocks its dependents."""
    by_id = {step.id: step for step in steps}
    running = {}

    async def run(step):
        inputs = {}
        for dependency in step.dependencies:
            output, metadata = await schedule(by_id[dependency])
            if metadata.get("validation_passed") is not True:
                return "Skipped because a required step failed.", {"validation_passed": False}
            inputs[dependency] = output
        return await execute(step, inputs)

    def schedule(step):
        if step.id not in running:
            running[step.id] = group.create_task(run(step))
        return running[step.id]

    async with asyncio.TaskGroup() as group:
        ordered = [schedule(step) for step in steps]
    return [task.result() for task in ordered]
