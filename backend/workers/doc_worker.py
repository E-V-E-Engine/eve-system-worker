"""
Documentation Worker for E.V.E. System - WITH FULL DOCUMENT PARSING
Specializes in: Technical writing, documentation, guides, manuals
Can read and process .docx, .pdf, .txt and other document files!
NOW WITH PDF/DOCX FILE GENERATION!
"""

import os
import sys

# ── Load .env from backend root BEFORE anything else ─────────────────────────
_WORKERS_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.abspath(os.path.join(_WORKERS_DIR, ".."))
_ENV_FILE    = os.path.join(_BACKEND_DIR, ".env")

from dotenv import load_dotenv
loaded = load_dotenv(_ENV_FILE, override=True)
print(f"📋 .env loaded from: {_ENV_FILE}  (found={loaded})")
print(f"   MASTER_HOST = {os.getenv('MASTER_HOST', 'NOT SET')}")
print(f"   WORKER_HOST = {os.getenv('WORKER_HOST', 'NOT SET')}")
# ─────────────────────────────────────────────────────────────────────────────

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

import re
import time
import base64
import asyncio
from worker_base import BaseWorker
from document_parser import process_uploaded_files
from file_generator import generate_file
from openai import OpenAI

# ─────── NETWORK RESILIENCE HELPERS ───────────────────────────────────────
def _is_network_error(exc: Exception) -> bool:
    """Detect if exception is a network/timeout issue that should trigger retry."""
    err_str = str(exc).lower()
    return any(x in err_str for x in [
        'timeout', 'connection', 'network', 'refused', 'unreachable',
        'broken pipe', 'connection reset', 'temporarily unavailable',
        '503', '502', '429', 'econnreset', 'econnrefused'
    ])

async def retry_with_backoff(
    coro_func,
    max_retries: int = 3,
    initial_delay: float = 1.0,
    max_delay: float = 30.0,
    backoff_factor: float = 2.0,
    logger_func=None
):
    """
    Retry an async function with exponential backoff.
    Only retries on network errors; other exceptions fail immediately.
    """
    delay = initial_delay
    last_error = None
    
    for attempt in range(max_retries):
        try:
            return await coro_func()
        except Exception as e:
            last_error = e
            if not _is_network_error(e):
                raise
            if attempt < max_retries - 1:
                if logger_func:
                    logger_func(f"⚠️ Network error (attempt {attempt+1}/{max_retries}): {str(e)[:80]} — retrying in {delay:.1f}s...")
                await asyncio.sleep(delay)
                delay = min(delay * backoff_factor, max_delay)
            else:
                if logger_func:
                    logger_func(f"❌ Network error persisted after {max_retries} attempts.")
    raise last_error

def sync_retry_with_backoff(
    func,
    *args,
    max_retries: int = 3,
    initial_delay: float = 1.0,
    max_delay: float = 30.0,
    backoff_factor: float = 2.0,
    logger_func=None,
    **kwargs
):
    """
    Retry a synchronous function with exponential backoff.
    Only retries on network errors; other exceptions fail immediately.
    """
    delay = initial_delay
    last_error = None
    
    for attempt in range(max_retries):
        try:
            return func(*args, **kwargs)
        except Exception as e:
            last_error = e
            if not _is_network_error(e):
                raise
            if attempt < max_retries - 1:
                if logger_func:
                    logger_func(f"⚠️ Network error (attempt {attempt+1}/{max_retries}): {str(e)[:80]} — retrying in {delay:.1f}s...")
                time.sleep(delay)
                delay = min(delay * backoff_factor, max_delay)
            else:
                if logger_func:
                    logger_func(f"❌ Network error persisted after {max_retries} attempts.")
    raise last_error


class DocumentationWorker(BaseWorker):
    def __init__(self):
        super().__init__(
            worker_id="Worker-Documentation",
            specialization="documentation",
            port=5002
        )

        # ── Ollama Cloud (primary) ────────────────────────────────────────────
        self.ollama_api_key = os.getenv("OLLAMA_API_KEY")
        self.ollama_model   = "gemma3:27b-cloud"
        self.ollama_client  = None
        try:
            from ollama import Client as _OllamaClient
            if self.ollama_api_key:
                self.ollama_client = _OllamaClient(host=os.getenv("OLLAMA_HOST", "http://host.docker.internal:11434"), timeout=180)
                self.dashboard_log(f"✅ Ollama Cloud API ready (model: {self.ollama_model})")
                self.dashboard_log(f"   🔑 OLLAMA_API_KEY configured")
            else:
                self.dashboard_log("⚠️  No OLLAMA_API_KEY found. Ollama Cloud disabled.")
        except ImportError:
            self.dashboard_log("⚠️  Ollama Python package not installed. Run: pip install ollama")
        except Exception as e:
            self.dashboard_log(f"⚠️  Ollama Cloud init failed: {e}")

        # ── Groq (first fallback) ─────────────────────────────────────────────
        self.api_provider = None
        self.model        = None
        self.client       = None
        groq_key = os.getenv("GROQ_API_KEY")
        if groq_key:
            try:
                from groq import Groq
                self.client       = Groq(api_key=groq_key)
                self.api_provider = "groq"
                self.model        = "llama-3.3-70b-versatile"
                self.dashboard_log(f"✅ Groq API initialized (model: {self.model})")
                self.dashboard_log(f"   ⚡ Using Groq Llama 3.3 70B as fallback")
            except Exception as e:
                self.dashboard_log(f"⚠️  Groq init failed: {e}")

        if not self.client:
            raise ValueError("No GROQ_API_KEY found! Documentation worker needs Groq API key.")

        # ── Cerebras (second fallback) ────────────────────────────────────────
        self.cerebras_client = None
        self.cerebras_model  = "llama3.1-8b"
        cerebras_key = os.getenv("CEREBRAS_API_KEY")
        if cerebras_key:
            try:
                self.cerebras_client = OpenAI(
                    api_key=cerebras_key,
                    base_url="https://api.cerebras.ai/v1",
                )
                self.dashboard_log(f"✅ Cerebras fallback ready (model: {self.cerebras_model})")
            except Exception as e:
                self.dashboard_log(f"⚠️  Cerebras init failed: {e}")

        # ── Image generation ──────────────────────────────────────────────────
        self.image_model          = "flux"
        self.pollinations_api_key = os.getenv("POLLINATIONS_API_KEY")
        if self.pollinations_api_key:
            self.dashboard_log(f"🎨 Image generation enabled (Pollinations: {self.image_model}) [Authenticated]")
        else:
            self.dashboard_log(f"⚠️  POLLINATIONS_API_KEY not found! Image generation may fail.")

        self.dashboard_log(f"📎 File processing enabled")
        self.dashboard_log(f"📄 PDF/DOCX generation enabled")

    # ─────────────────────────────────────────────────────────────────────────

    def is_image_task(self, prompt: str) -> bool:
        """
        Returns True ONLY when the user is explicitly asking for a visual/image
        to be generated as output.

        FIX: The old version matched vague single words like "draw", "chart",
        "visualize", "sketch", "render" which fired on normal writing requests
        like "draw a story", "visualize the concept", "chart the arc".

        New logic uses 3 strict rules so figurative language never triggers
        image generation accidentally.
        """
        p = prompt.lower()

        # ── Rule 1: Unambiguous multi-word phrases that always mean image output
        explicit_phrases = [
            "generate image",       "generate an image",        "generate a image",
            "create image",         "create an image",          "create a image",
            "make an image",        "make a image",             "make image",
            "generate photo",       "create photo",             "make a photo",
            "generate picture",     "create picture",           "make a picture",
            "generate img",         "create img",
            "generate pic",         "create pic",
            "generate logo",        "create logo",              "make a logo",
            "generate poster",      "create poster",            "make a poster",
            "generate banner",      "create banner",            "make a banner",
            "generate icon",        "create icon",              "make an icon",
            "generate illustration","create illustration",       "make an illustration",
            "generate artwork",     "create artwork",           "make artwork",
            "draw me an image",     "draw me a picture",        "draw me a photo",
            "draw me a logo",       "draw me a poster",         "draw me a banner",
        ]
        if any(phrase in p for phrase in explicit_phrases):
            return True

        # ── Rule 2: Action verb + explicit visual-output noun ─────────────────
        # e.g. "draw a logo", "sketch an icon", "render a poster"
        # but NOT "draw a story", "sketch the outline", "render the idea"
        action_verbs = r'\b(draw|sketch|render|paint|illustrate)\b'
        visual_nouns = (
            r'\b(image|picture|photo|photograph|logo|icon|poster|banner|'
            r'illustration|artwork|graphic|thumbnail|avatar|portrait|'
            r'landscape|wallpaper|meme|infographic|visual|pixel art)\b'
        )
        if re.search(action_verbs, p) and re.search(visual_nouns, p):
            return True

        # ── Rule 3: Diagram/chart/flowchart — only with an explicit create verb
        # "generate a flowchart" ✅  |  "the flowchart shows…" ❌
        # "create a diagram"     ✅  |  "explain this diagram"  ❌
        create_verbs  = r'\b(generate|create|make|draw|build|produce)\b'
        diagram_nouns = (
            r'\b(flowchart|flow chart|diagram|chart|wireframe|mockup|'
            r'mind map|mindmap|architecture diagram|system diagram|'
            r'network diagram|class diagram|sequence diagram|erd|'
            r'entity.relationship diagram)\b'
        )
        if re.search(create_verbs, p) and re.search(diagram_nouns, p):
            return True

        return False

    # ─────────────────────────────────────────────────────────────────────────

    async def execute_task(self, prompt: str, files: list = None):
        """Route to documentation, image, or file generation."""

        file_content = ""
        if files:
            self.dashboard_log(f"\n📎 Received {len(files)} file(s) - parsing documents...")
            file_content = process_uploaded_files(files)

        if self.is_image_task(prompt):
            self.dashboard_log("ℹ️ Image task detected: routing to image generation only.")
            return await self.generate_image(prompt)

        full_prompt = prompt
        if file_content:
            full_prompt = f"{file_content}\n\n=== User Request ===\n{prompt}"
        return await self.execute_documentation_task(full_prompt, files=files)

    # ─────────────────────────────────────────────────────────────────────────

    async def generate_image(self, prompt: str):
        self.dashboard_log(f"\n{'='*60}")
        self.dashboard_log(f"🎨 IMAGE GENERATION REQUESTED")
        self.dashboard_log(f"{'='*60}")
        self.dashboard_log(f"Prompt: {prompt}")

        start_time = time.time()

        clean_prompt = prompt
        if "=== Current Request ===" in prompt:
            parts = prompt.split("=== Current Request ===")
            if len(parts) > 1:
                clean_prompt = parts[1].strip()
                if clean_prompt.startswith("User:"):
                    clean_prompt = clean_prompt.replace("User:", "", 1).strip()

        try:
            import requests
            from urllib.parse import quote

            self.dashboard_log(f"🌐 Using Pollinations API with {self.image_model} model...")

            encoded_prompt   = quote(clean_prompt)
            pollinations_url = f"https://gen.pollinations.ai/image/{encoded_prompt}?model={self.image_model}"
            headers          = {"Authorization": f"Bearer {self.pollinations_api_key}"}

            def fetch_image():
                return requests.get(pollinations_url, headers=headers, timeout=60)

            response = sync_retry_with_backoff(
                fetch_image,
                max_retries=4,
                initial_delay=3.0,
                max_delay=20.0,
                logger_func=self.dashboard_log
            )

            if response.status_code == 200:
                img_base64     = base64.b64encode(response.content).decode('utf-8')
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
            self.dashboard_log(f"❌ Image generation failed: {e}")
            return {
                "result": f"❌ **Image Generation Failed**\n\nError: {str(e)}\n\nPlease try again.",
                "success": False,
                "execution_time": execution_time,
                "task_type": "image_generation"
            }

    # ─────────────────────────────────────────────────────────────────────────

    async def detect_file_request(self, prompt: str) -> dict:
        """
        Detect if user wants PDF or DOCX and extract a clean title via LLM.
        In multi-step tasks, the entire prompt (including previous steps) is passed,
        so we search the full prompt for file format keywords.
        
        Returns: {"type": file_type or None, "generate": bool, "title": str}
        """
        prompt_lower = prompt.lower()

        file_type = None
        if re.search(r'\bword\s*document\b|\bdocx\b', prompt_lower):
            file_type = "docx"
        elif re.search(r'\bpdf\b', prompt_lower):
            file_type = "pdf"

        if not file_type:
            return {"type": None, "generate": False, "title": "Document"}
        
        self.dashboard_log(f"✅ File generation requested: {file_type.upper()}")

        # ────────────────────────────────────────────────────────────────
        # EXTRACT TITLE FROM ORIGINAL REQUEST
        # ────────────────────────────────────────────────────────────────
        title = "Document"
        
        # Try to extract from "user's overall request was:" section if this is multi-step
        if "user's overall request was:" in prompt_lower:
            try:
                orig_match = re.search(r"user's overall request was:\s*(.+?)(?:\n|$)", prompt, re.IGNORECASE | re.DOTALL)
                if orig_match:
                    orig_request = orig_match.group(1).strip()
                    # Extract first 60 chars of meaningful words
                    stopwords = {"give", "me", "a", "an", "the", "some", "generate", "create",
                                 "make", "write", "pdf", "docx", "as", "and", "or", "be", "is"}
                    words = [w for w in re.findall(r'\b[a-zA-Z0-9]+', orig_request.lower()) if w not in stopwords]
                    if words:
                        title = "_".join(words[:4])
                        self.dashboard_log(f"📄 Extracted title from original request: {title}")
                        return {"type": file_type, "generate": True, "title": title}
            except Exception as e:
                self.dashboard_log(f"⚠️ Title extraction from original request failed: {e}")
        
        # Fallback: Use LLM to generate filename
        if self.client and title == "Document":
            try:
                title_prompt = f"""Generate a concise, 1 to 4 word filename for a document based on this user request.
USER REQUEST: "{prompt[:300]}"
RULES:
- Return ONLY the filename words, separated by underscores.
- Do NOT include the file extension (.pdf or .docx).
- Keep it extremely brief and highly relevant (e.g., "10_CSharp_Questions" or "Bengal_Tigers").
- No special characters or punctuation, just letters, numbers, and underscores.
FILENAME:"""
                def title_gen():
                    return self.client.chat.completions.create(
                        model="llama-3.3-70b-versatile",
                        messages=[{"role": "user", "content": title_prompt}],
                        temperature=0.1,
                        max_tokens=20
                    )

                response  = sync_retry_with_backoff(
                    title_gen,
                    max_retries=2,
                    initial_delay=1.0,
                    logger_func=self.dashboard_log
                )
                generated = response.choices[0].message.content.strip()
                clean_title = re.sub(r'[^a-zA-Z0-9_]', '', generated.replace(' ', '_'))
                if clean_title:
                    title = clean_title
                    self.dashboard_log(f"📄 LLM-generated document title: {title}")
            except Exception as e:
                self.dashboard_log(f"⚠️ LLM title generation failed: {e}")
                # Use simple fallback
                stopwords = {"give", "me", "a", "an", "the", "some", "generate", "create",
                             "make", "write", "pdf", "docx", "as"}
                words = [w for w in re.findall(r'\b[a-zA-Z0-9]+', prompt_lower) if w not in stopwords]
                if words:
                    title = "_".join(words[:4])
                    self.dashboard_log(f"📄 Fallback document title: {title}")

        return {"type": file_type, "generate": True, "title": title}

    # ─────────────────────────────────────────────────────────────────────────

    def extract_code_blocks(self, text: str) -> tuple[str, list]:
        """Extract all code blocks from text and return (cleaned_text, code_blocks)."""
        import re
        code_blocks = []
        # Match both fenced code blocks (```language...```) and standalone code
        pattern = r'```(\w*)\n(.*?)```'
        
        matches = list(re.finditer(pattern, text, re.DOTALL))
        if matches:
            for match in matches:
                language = match.group(1) or "python"
                code = match.group(2).strip()
                code_blocks.append({"language": language, "code": code})
        
        return code_blocks

    async def execute_documentation_task(self, prompt: str, files: list = None):
        self.dashboard_log(f"\n{'='*60}")
        self.dashboard_log(f"📥 DOCUMENTATION TASK RECEIVED")
        self.dashboard_log(f"{'='*60}")
        self.dashboard_log(f"Prompt: {prompt[:200]}...")

        start_time = time.time()

        try:
            has_uploaded_files = bool(files and any(
                not f.get('mime_type', '').startswith('image/') for f in files
            ))

            image_request = self.is_image_task(prompt)
            if image_request:
                # Should be routed earlier by execute_task, but double-check for safety.
                self.dashboard_log("ℹ️ Image keywords found in documentation path. Redirecting to generate_image.")
                return await self.generate_image(prompt)

            # ────────────────────────────────────────────────────────────────
            # DETECT CODE FROM PREVIOUS STEP (multi-step scenario)
            # ────────────────────────────────────────────────────────────────
            extracted_code_blocks = self.extract_code_blocks(prompt)
            code_context = ""
            if extracted_code_blocks:
                self.dashboard_log(f"🔍 Detected {len(extracted_code_blocks)} code block(s) from previous step")
                code_context = "\n\n## CODE TO INCLUDE:\n"
                for i, block in enumerate(extracted_code_blocks, 1):
                    lang = block["language"]
                    code = block["code"]
                    code_context += f"\n### Code Block {i} ({lang}):\n```{lang}\n{code}\n```\n"
                self.dashboard_log(f"📝 Code context prepared: {len(code_context)} chars")

            if has_uploaded_files:
                system_role = """You are an expert document analyst and summariser.

YOUR TASK:
The user has uploaded one or more documents. Read the provided file content carefully and fulfil their request (summarise, explain, extract, answer questions, etc.).

RESPONSE STANDARDS:
- Write in clear, professional prose.
- Use Markdown headers, bullet points, and tables where helpful.
- Be thorough but concise — every sentence should add value.
- Do NOT fabricate information not present in the uploaded documents.
- Do NOT generate a new PDF or document — just answer the user's request in plain Markdown.

IMPORTANT:
- Answer DIRECTLY — no preamble like "Sure!", "Certainly!", "Here is your summary".
- Focus solely on the uploaded content and the user's question."""
            else:
                system_role = """You are an elite technical writer and documentation specialist.

CRITICAL MISSION:
You are generating the ACTUAL contents of a document/PDF.
DO NOT write "This document outlines...", DO NOT write "The PDF will consist of...", DO NOT write a plan.
WRITE THE ACTUAL DOCUMENT ITSELF. If the user asks for a flyer, write the text of the flyer. If they ask for a manual, write the actual manual.

CODE HANDLING:
If the prompt contains code blocks from a previous step:
- INCLUDE THE CODE in the document output under appropriate headers
- Use proper Markdown fenced code blocks with language specification (```python, ```javascript, etc)
- Do NOT modify or simplify the code from previous steps — include it EXACTLY as provided
- Add explanatory text AROUND the code describing what it does

RESPONSE STANDARDS:
- Output raw Markdown. It will be rendered directly into a PDF.
- Use professional prose appropriate for the requested audience.
- Structure with headers (##, ###), bullet points, and tables where appropriate.
- Be comprehensive but efficient — every sentence should add value.

EMBEDDING VISUALS:
ONLY embed images if the user EXPLICITLY asked for a visual asset such as a flyer, advertisement, poster, or marketing material.
DO NOT embed images in reports, analyses, guides, manuals, or documentation.
When embedding IS appropriate, use this exact Markdown syntax:
![Description here](https://image.pollinations.ai/prompt/Detailed%20visual%20description%20here?model=flux)
(Replace spaces with %20 in the URL prompt).

IMPORTANT:
- Answer DIRECTLY — no preamble, no "Here is your document", no "certainly!".
- Do NOT include code for PDF generation (like iTextSharp) — the system handles the export automatically."""

            # Build prompt with code context if available
            if code_context:
                full_prompt = f"""{system_role}

{code_context}

User request: {prompt}"""
            else:
                full_prompt = f"""{system_role}

User request: {prompt}"""

            result   = None
            img_desc = None

            # 1. Try Ollama Cloud (primary) with retry resilience
            if self.ollama_client:
                try:
                    images_b64 = []
                    if files:
                        for f in files:
                            if f.get('mime_type', '').startswith('image/'):
                                images_b64.append(f.get('content'))

                    message_payload = {"role": "user", "content": full_prompt}
                    if images_b64:
                        message_payload["images"] = images_b64

                    def ollama_call():
                        return self.ollama_client.chat(
                            model=self.ollama_model,
                            messages=[message_payload]
                        )

                    response = sync_retry_with_backoff(
                        ollama_call,
                        max_retries=3,
                        initial_delay=2.0,
                        logger_func=self.dashboard_log
                    )
                    result = response.message.content
                    self.dashboard_log(f"   ✅ Ollama Cloud ({self.ollama_model}) succeeded")
                    if images_b64:
                        img_desc = result.strip().split('\n')[0][:200]
                except Exception as ollama_err:
                    img_desc = None
                    self.dashboard_log(f"   ⚠️ Ollama Cloud failed: {ollama_err} — falling back to Groq")

            # If image files were attached but Ollama failed, don't send to text-only models
            has_images = bool(files and any(f.get('mime_type', '').startswith('image/') for f in files))
            if has_images and not result:
                return {
                    "result": "⚠️ Vision model is currently busy. Please try again in a moment — your image will be analyzed by the AI vision model.",
                    "success": False,
                    "execution_time": time.time() - start_time,
                    "task_type": "documentation"
                }

            # 2. Fallback to Groq with retry resilience
            if not result:
                try:
                    def groq_call():
                        return self.client.chat.completions.create(
                            model=self.model,
                            messages=[{"role": "user", "content": full_prompt}],
                            temperature=0.3,
                            max_tokens=8000
                        )

                    response = sync_retry_with_backoff(
                        groq_call,
                        max_retries=3,
                        initial_delay=2.0,
                        logger_func=self.dashboard_log
                    )
                    result = response.choices[0].message.content
                    self.dashboard_log(f"   ✅ Groq ({self.model}) succeeded")
                except Exception as groq_err:
                    err_msg = str(groq_err)
                    self.dashboard_log(f"   ⚠️ Groq failed: {err_msg}")

                    # 3. Fallback to Cerebras with retry resilience
                    if self.cerebras_client:
                        self.dashboard_log(f"   🔄 Attempting Cerebras fallback ({self.cerebras_model})...")
                        try:
                            def cerebras_call():
                                return self.cerebras_client.chat.completions.create(
                                    model=self.cerebras_model,
                                    messages=[{"role": "user", "content": full_prompt}],
                                    temperature=0.3,
                                    max_tokens=8000
                                )

                            c_response = sync_retry_with_backoff(
                                cerebras_call,
                                max_retries=3,
                                initial_delay=2.0,
                                logger_func=self.dashboard_log
                            )
                            result = c_response.choices[0].message.content
                            self.dashboard_log("   ✅ Cerebras Cloud succeeded")
                        except Exception as c_err:
                            self.dashboard_log(f"   ❌ Cerebras fallback failed: {c_err}")

                    if not result:
                        if "rate limit" in err_msg.lower() or "429" in err_msg.lower():
                            return {
                                "result": f"❌ **API Rate Limit Reached**\n\nThe LLM API (Groq) is currently rate-limited. Please wait a few minutes and try again.\n\n`Detailed error: {err_msg[:150]}`",
                                "success": False,
                                "execution_time": time.time() - start_time,
                                "task_type": "documentation",
                                "validation_passed": True
                            }
                        else:
                            raise groq_err

            execution_time = time.time() - start_time

            # Strip any image markdown from non-image tasks
            if not self.is_image_task(prompt):
                result = re.sub(r'!\[.*?\]\(.*?\)', '', result)
                result = re.sub(r'<img[^>]*>', '', result, flags=re.IGNORECASE)

            self.dashboard_log(f"✅ Documentation task completed in {execution_time:.2f}s")
            self.dashboard_log(f"📏 Response length: {len(result)} characters")

            # ────────────────────────────────────────────────────────────────
            # FILE GENERATION REQUEST DETECTION
            # ────────────────────────────────────────────────────────────────
            # In multi-step tasks, we need to check the FULL prompt for file request
            # because the original user request might be embedded within previous step's output
            file_info = await self.detect_file_request(prompt)
            self.dashboard_log(f"🔍 File detection result: {file_info}")

            response_data = {
                "result": result,
                "success": True,
                "execution_time": execution_time,
                "task_type": "documentation"
            }

            if img_desc:
                response_data["image_description"] = img_desc

            # Hard guard: uploaded files = user is querying them, not making a new doc
            if files:
                file_info["generate"] = False

            if file_info["generate"]:
                try:
                    self.dashboard_log(f"\n{'='*60}")
                    self.dashboard_log(f"📄 GENERATING {file_info['type'].upper()} FILE")
                    self.dashboard_log(f"{'='*60}")
                    self.dashboard_log(f"📌 Title: {file_info['title']}")
                    self.dashboard_log(f"📌 Content length: {len(result)} characters")
                    
                    start_gen = time.time()
                    file_data, filename, mime_type = generate_file(
                        result, file_info["type"], file_info["title"]
                    )
                    gen_time = time.time() - start_gen
                    
                    # Encode file to base64 for transport
                    file_bytes = file_data.getvalue()
                    file_base64 = base64.b64encode(file_bytes).decode('utf-8')
                    
                    # Verify file was created
                    if not file_bytes or len(file_bytes) == 0:
                        raise ValueError("Generated file is empty!")
                    
                    response_data["file"] = {
                        "filename":  filename,
                        "content":   file_base64,
                        "mime_type": mime_type
                    }
                    
                    self.dashboard_log(f"✅ {file_info['type'].upper()} generated successfully!")
                    self.dashboard_log(f"   📦 Filename: {filename}")
                    self.dashboard_log(f"   📊 File size: {len(file_bytes):,} bytes")
                    self.dashboard_log(f"   ⏱️ Generation time: {gen_time:.2f}s")
                    self.dashboard_log(f"   🔗 Base64 payload: {len(file_base64):,} chars")
                    
                except Exception as e:
                    self.dashboard_log(f"\n❌ {file_info['type'].upper()} GENERATION FAILED")
                    self.dashboard_log(f"   Error: {str(e)}")
                    import traceback
                    traceback.print_exc()
                    
                    # Add error message to result but keep the text content
                    response_data["result"] += f"\n\n---\n\n⚠️ **{file_info['type'].upper()} Generation Failed**\n\nError: {str(e)}\n\nThe documentation content is available above, but file export encountered an issue. Please try again."
                    response_data["file_generation_error"] = str(e)
            else:
                self.dashboard_log(f"ℹ️ No file generation requested — returning documentation as text only")

            self.dashboard_log(f"📤 DOCUMENTATION TASK COMPLETE")
            self.dashboard_log(f"{'='*60}")
            self.dashboard_log(f"📊 Final Response Payload:")
            self.dashboard_log(f"   ✅ success: {response_data.get('success')}")
            self.dashboard_log(f"   📝 result length: {len(response_data.get('result', ''))} chars")
            self.dashboard_log(f"   ⏱️ execution_time: {response_data.get('execution_time', 0):.2f}s")
            self.dashboard_log(f"   📦 file included: {'YES' if 'file' in response_data else 'NO'}")
            if 'file' in response_data:
                self.dashboard_log(f"      └─ {response_data['file']['filename']} ({response_data['file']['mime_type']})")
            self.dashboard_log(f"   🏷️ task_type: {response_data.get('task_type')}")
            
            return response_data

        except Exception as e:
            execution_time = time.time() - start_time
            self.dashboard_log(f"❌ Documentation task failed: {e}")
            return {
                "result": f"Error: {str(e)}",
                "success": False,
                "execution_time": execution_time,
                "task_type": "documentation"
            }


if __name__ == "__main__":
    worker = DocumentationWorker()
    worker.start()