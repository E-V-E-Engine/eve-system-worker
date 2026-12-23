"""Shared input preparation for coding and analysis workers."""
import asyncio

from document_parser import process_uploaded_files
from worker_base import BaseWorker


class PreparedWorker(BaseWorker):
    async def execute_task(self, prompt: str, files: list = None):
        if self.is_image_task(prompt):
            data = {"stage": "image", "prompt": prompt}
        else:
            if files:
                content = await asyncio.to_thread(process_uploaded_files, files)
                if content:
                    prompt = f"{prompt}\n\n{content}"
            # Text is already embedded in the prompt. Only vision needs raw bytes.
            images = [file for file in files or [] if file.get("mime_type", "").startswith("image/")]
            data = {"stage": self.specialization, "prompt": prompt, "images": images}

        await self.save_checkpoint(data)
        return await self.continue_checkpoint(data)

    async def resume_task(self, data):
        # BaseWorker atomically consumes the checkpoint before any provider call.
        if data["stage"] == "image":
            return await self.generate_image(data["prompt"])
        if data["stage"] != self.specialization:
            raise ValueError("Checkpoint belongs to a different worker type")
        return await self.generate_answer(data["prompt"], files=data["images"])
