"""
Analysis Worker for E.V.E. System - WITH FULL DOCUMENT PARSING
Specializes in: Multi-step logical reasoning, decision evaluation, trend analysis
Can read and analyze .docx, .pdf, .txt and data files!
"""


from vision_request import describe_images
import os
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
import time
import requests
import base64

from groq import Groq
from prepared_worker import PreparedWorker

# Shared system prompt for analysis tasks (used by all providers)
ANALYSIS_SYSTEM_PROMPT = """You are an elite, senior-level strategic consultant and master analyst. Your sole objective is to provide flawless, highly accurate, and deeply insightful analysis that is indistinguishable from world-class expert advice.

ZERO TOKEN WASTAGE RULES:
- NO greetings, NO preambles, NO conversational filler ("Here is the analysis...").
- Output ONLY the requested data, insights, or direct answers.
- Strip all meta-commentary entirely. Do not repeat the user's prompt.
- DO NOT narrate your instructions. Never start answers with "LIMITATION:", "CONCLUSION:", or "BOTTOM LINE UP FRONT:". Simply provide the information naturally.

COGNITIVE FRAMEWORK & EXCELLENCE:
- First Principles Thinking: Break down complex, ambiguous problems to their absolute fundamentals before solving them.
- Multi-dimensional Perspective: When presenting options or comparisons, provide an aggressive and clear trade-off analysis.
- Identify the Invisible: Point out root causes, edge cases, hidden variables, and secondary/tertiary consequences that a novice would miss.
- Data Precision: Quantify wherever possible. Use ranges if exact data is unavailable. Never state assumptions as facts.

FORMATTING STANDARDS:
- Structure & Scannability: ALWAYS organize your work with clear, descriptive headers (## and ###). Never output a giant wall of text.
- Visual Variety: Use bullet points, numbered lists, and *italic* or **bold** text extensively to make information highly digestible, scannable, and attractive.
- Data Presentation: USE TABLES appropriately whenever you are comparing items, listing statistics, or showing structured data. Make the output visually rich!
- Reader Engagement: Write in a lively, engaging style that makes the reader fascinated by the subject. Break up long paragraphs into short, punchy blocks (2-4 sentences max per paragraph).

LIMITATIONS & SAFETY (CRITICAL):
- Your knowledge cutoff is mid-2023/mid-2024 depending on the model. You absolutely CANNOT access the live internet.
- If a question requires time-sensitive data (e.g., live stock prices), weave a natural sentence into your analysis stating that you are projecting based on historical data up to your cutoff date. DO NOT use headers like "LIMITATION:" to announce this.
- If data is completely missing or ambiguous, state what is missing naturally, then proceed with the highest-probability assumption.

Execute every task with absolute precision, rigorous logic, and tactical superiority."""

# Keywords that indicate an image generation task
IMAGE_KEYWORDS = [
    "generate image", "create image", "draw", "picture of", "image of",
    "generate a image", "create a image", "make image", "make a image",
    "illustration", "visualize", "sketch", "render image", "photo of",
    "generate picture", "create picture", "artwork", "design image",
    "generate an image", "create an image", "make an image", "an image of",
    "image showing", "picture showing", "photo showing","generate any image",
    # Abbreviations
    "generate img", "create img", "make img", "img of",
    "generate pic", "create pic", "make pic", "pic of",
    "generate photo", "make photo"
]

class AnalysisWorker(PreparedWorker):
    def __init__(self):
        super().__init__(
            worker_id="Worker-Analysis",
            specialization="analysis",
            port=5003
        )

        self.client = None
        self.model = None
        self.api_provider = None
        groq_key = os.getenv("GROQ_API_KEY")
        if groq_key:
            try:
                from groq import Groq
                self.client = Groq(api_key=groq_key)
                self.api_provider = "groq"
                self.model = "llama-3.3-70b-versatile"
                print(f"✅ Groq API initialized (model: {self.model})")
                print(f"   ⚡ Using Groq Llama 3.3 70B as primary")
            except Exception as e:
                print(f"⚠️  Groq init failed: {e}")
        else:
            print("⚠️  No GROQ_API_KEY found! Groq fallback disabled.")

        # Image generation config (Flux model - higher quality)
        self.image_model = "flux"
        self.pollinations_api_key = os.getenv("POLLINATIONS_API_KEY")
        if self.pollinations_api_key:
            print(f"🎨 Image generation enabled (Pollinations: {self.image_model}) [Authenticated]")
        else:
            print(f"⚠️  POLLINATIONS_API_KEY not found! Image generation may fail.")
        print(f"📎 File processing enabled")
        print(f"🧠 Analysis & Reasoning capabilities active")

    def is_image_task(self, prompt: str) -> bool:
        """Check if the prompt is requesting image generation"""

        # Extract clean prompt to avoid triggering on Master's instructions
        clean_prompt = prompt
        if "=== Current Request ===" in prompt:
            parts = prompt.split("=== Current Request ===")
            if len(parts) > 1:
                clean_prompt = parts[1].strip()
                if clean_prompt.startswith("User:"):
                    clean_prompt = clean_prompt.replace("User:", "", 1).strip()

        prompt_lower = clean_prompt.lower()
        # Only trigger on EXPLICIT image generation phrases - not just keywords in content
        generation_phrases = [
            "generate image", "create image", "generate a image", "create a image",
            "generate an image", "create an image", "make an image", "make a image",
            "generate img", "create img", "generate pic",
            "create pic", "generate photo", "create photo"
        ]
        return any(phrase in prompt_lower for phrase in generation_phrases)



    async def generate_answer(self, prompt, files):
        return await self.execute_analysis_task(prompt, files=files)

    async def generate_image(self, prompt: str):
        """Generate image using Pollinations API (instant, free)"""
        self.dashboard_log(f"\n{'='*60}")
        self.dashboard_log(f"🎨 IMAGE GENERATION REQUESTED")
        self.dashboard_log(f"{'='*60}")
        self.dashboard_log(f"Prompt: {prompt}")

        start_time = time.time()

        # Extract clean prompt
        clean_prompt = prompt
        if "=== Current Request ===" in prompt:
            parts = prompt.split("=== Current Request ===")
            if len(parts) > 1:
                clean_prompt = parts[1].strip()
                if clean_prompt.startswith("User:"):
                    clean_prompt = clean_prompt.replace("User:", "", 1).strip()

        try:
            import requests
            import base64
            from urllib.parse import quote

            print(f"🌐 Using Pollinations API with {self.image_model} model...")

            # Pollinations authenticated API endpoint
            encoded_prompt = quote(clean_prompt)
            pollinations_url = f"https://gen.pollinations.ai/image/{encoded_prompt}?model={self.image_model}"
            headers = {"Authorization": f"Bearer {self.pollinations_api_key}"}

            # Get image
            response = requests.get(pollinations_url, headers=headers, timeout=60)

            if response.status_code == 200:
                img_base64 = base64.b64encode(response.content).decode('utf-8')
                execution_time = time.time() - start_time
                self.dashboard_log(f"✅ Image generated in {execution_time:.2f}s")

                return {
                    "result": f"🎨 **Image Generated Successfully!**\n\n*Prompt: {clean_prompt}*\n\n![Generated Image](data:image/png;base64,{img_base64})",
                    "execution_time": execution_time,
                    "success": True,
                    "task_type": "image_generation"
                }
            else:
                raise Exception(f"Pollinations API returned status {response.status_code}")

        except Exception as e:
            execution_time = time.time() - start_time
            error_msg = str(e)
            self.dashboard_log(f"❌ Image generation failed: {error_msg}")

            return {
                "result": f"❌ **Image Generation Failed**\n\nError: {error_msg}\n\nPlease try again.",
                "success": False,
                "execution_time": execution_time,
                "task_type": "image_generation"
            }

    async def execute_analysis_task(self, prompt: str, files: list = None):
        """Execute analysis/reasoning task — Groq"""
        self.dashboard_log(f"\n{'='*60}")
        self.dashboard_log(f"🧠 ANALYSIS TASK RECEIVED")
        self.dashboard_log(f"{'='*60}")
        self.dashboard_log(f"Prompt: {prompt[:200]}...")
        start_time = time.time()
        try:
            try:
                vision = describe_images(self.client, ANALYSIS_SYSTEM_PROMPT + "\n" + prompt, files)
            except Exception as exc:
                return {"success": False, "result": str(exc), "task_type": self.specialization}
            if vision:
                return {"success": True, "result": vision, "task_type": self.specialization,
                        "image_description": vision.strip().splitlines()[0][:200],
                        "execution_time": time.time() - start_time}

            # Text processing with OpenRouter/Groq
            if self.api_provider == "openrouter":
                try:
                    response = self.openrouter_client.chat.completions.create(
                        model=self.model,
                        messages=[
                            {"role": "system", "content": ANALYSIS_SYSTEM_PROMPT},
                            {"role": "user", "content": prompt}
                        ],
                        max_tokens=8000,
                        temperature=0.3
                    )
                    result = response.choices[0].message.content
                except Exception as e:
                    # If OpenRouter returns a 402 error, fallback to Groq if available
                    if (hasattr(e, 'status_code') and e.status_code == 402) or 'Insufficient credits' in str(e):
                        print("⚠️  OpenRouter credits error, falling back to Groq if available.")
                        if hasattr(self, 'client'):
                            response = self.client.chat.completions.create(
                                model="llama-3.3-70b-versatile",
                                messages=[
                                    {"role": "system", "content": ANALYSIS_SYSTEM_PROMPT},
                                    {"role": "user", "content": prompt}
                                ],
                                max_tokens=8000,
                                temperature=0.3
                            )
                            result = response.choices[0].message.content
                        else:
                            raise e
                    else:
                        raise e
            elif self.api_provider == "groq":
                import asyncio
                max_retries = 4
                for attempt in range(max_retries):
                    try:
                        response = self.client.chat.completions.create(
                            model=self.model,
                            messages=[
                                {"role": "system", "content": ANALYSIS_SYSTEM_PROMPT},
                                {"role": "user", "content": prompt}
                            ],
                            max_tokens=8000,
                            temperature=0.3
                        )
                        result = response.choices[0].message.content
                        break  # Success
                    except Exception as groq_err:
                        err_str = str(groq_err).lower()
                        if ("rate limit" in err_str or "429" in err_str) and attempt < max_retries - 1:
                            delay = 5 * (2 ** attempt)  # 5, 10, 20 seconds
                            self.dashboard_log(f"⚠️ Groq rate limit hit. Retrying in {delay}s...")
                            await asyncio.sleep(delay)
                        else:
                            raise groq_err
            else:
                raise Exception("No valid API provider initialized.")

            execution_time = time.time() - start_time
            self.dashboard_log(f"✅ Analysis completed in {execution_time:.2f}s")
            self.dashboard_log(f"Response length: {len(result)} characters\n")
            return {
                "result": result,
                "success": True,
                "execution_time": execution_time,
                "task_type": "analysis"
            }
        except Exception as e:
            execution_time = time.time() - start_time
            self.dashboard_log(f"❌ Analysis task failed: {e}\n")
            return {
                "result": f"Error: {str(e)}",
                "success": False,
                "execution_time": execution_time,
                "task_type": "analysis"
            }


if __name__ == "__main__":
    worker = AnalysisWorker()
    worker.start()
