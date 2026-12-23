"""
Documentation Worker for E.V.E. System - WITH FULL DOCUMENT PARSING
Specializes in: Technical writing, documentation, guides, manuals
Can read and process .docx, .pdf, .txt and other document files!
NOW WITH PDF/DOCX FILE GENERATION!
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
import asyncio
import google.generativeai as genai
from openai import OpenAI
from worker_base import BaseWorker
from document_parser import process_uploaded_files
from file_generator import generate_file



class DocumentationWorker(BaseWorker):
    def __init__(self):
        super().__init__(
            worker_id="Worker-Documentation",
            specialization="documentation",
            port=5002
        )

        self.api_provider = None
        self.model = None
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

        if not self.api_provider:
            raise ValueError("No GROQ_API_KEY found! Documentation worker needs Groq API key.")

        self.cerebras_client = None
        self.cerebras_model = "llama3.1-8b"
        cerebras_key = os.getenv("CEREBRAS_API_KEY")
        if cerebras_key:
            try:
                self.cerebras_client = OpenAI(
                    api_key=cerebras_key,
                    base_url="https://api.cerebras.ai/v1",
                )
                print(f"✅ Cerebras primary ready (model: {self.cerebras_model})")
            except Exception as e:
                print(f"⚠️  Cerebras init failed: {e}")

        # Image generation config (Flux model - higher quality)
        self.image_model = "flux"
        self.pollinations_api_key = os.getenv("POLLINATIONS_API_KEY")
        if self.pollinations_api_key:
            print(f"🎨 Image generation enabled (Pollinations: {self.image_model}) [Authenticated]")
        else:
            print(f"⚠️  POLLINATIONS_API_KEY not found! Image generation may fail.")
        print(f"📎 File processing enabled")
        print(f"📄 PDF/DOCX generation enabled")

    def is_image_task(self, prompt: str) -> bool:
        """Check if the prompt is requesting image generation"""
        prompt_lower = prompt.lower()
        # Only trigger on EXPLICIT image generation phrases - not just keywords in content
        generation_phrases = [
            "generate image", "create image", "generate a image", "create a image",
            "generate an image", "create an image", "make an image", "make a image",
            "generate img", "create img", "generate pic",
            "create pic", "generate photo", "create photo"
        ]
        return any(phrase in prompt_lower for phrase in generation_phrases)



    async def execute_task(self, prompt: str, files: list = None):
        """Execute task - routes to documentation, image, or file generation"""

        # Process uploaded files with proper document parsing
        file_content = ""
        if files:
            print(f"\n📎 Received {len(files)} file(s) - parsing documents...")
            file_content = process_uploaded_files(files)

        # Check if it's an image task
        if self.is_image_task(prompt):
            return await self.generate_image(prompt)
        else:
            # Add file content to prompt if available
            full_prompt = prompt
            if file_content:
                full_prompt = f"{file_content}\n\n=== User Request ===\n{prompt}"
            return await self.execute_documentation_task(full_prompt, files=files)

    async def generate_image(self, prompt: str):
        """Generate image using Pollinations API (instant, free)"""
        print(f"\n{'='*60}")
        print(f"🎨 IMAGE GENERATION REQUESTED")
        print(f"{'='*60}")
        print(f"Prompt: {prompt}")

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
                print(f"✅ Image generated in {execution_time:.2f}s")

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
            print(f"❌ Image generation failed: {error_msg}")

            return {
                "result": f"❌ **Image Generation Failed**\n\nError: {error_msg}\n\nPlease try again.",
                "success": False,
                "execution_time": execution_time,
                "task_type": "image_generation"
            }

    async def detect_file_request(self, prompt: str, *, generate_title=True) -> dict:
        """Detect if user wants PDF or DOCX file and intelligently extract a clean title."""
        import re
        prompt_lower = prompt.lower()

        # Check for DOCX vs PDF
        file_type = None
        if re.search(r'\bword\s*document\b|\bdocx\b', prompt_lower):
            file_type = "docx"
        elif re.search(r'\bpdf\b', prompt_lower):
            file_type = "pdf"

        if not file_type:
            return {"type": None, "generate": False, "title": "Document"}

        # Title extraction via LLM for perfect naming
        title = "Document"
        if self.client and generate_title:
            try:
                title_prompt = f"""Generate a concise, 1 to 4 word filename for a document based on this user request.
USER REQUEST: "{prompt}"
RULES:
- Return ONLY the filename words, separated by underscores.
- Do NOT include the file extension (.pdf or .docx).
- Keep it extremely brief and highly relevant (e.g., "10_CSharp_Questions" or "Bengal_Tigers").
- No special characters or punctuation, just letters, numbers, and underscores.
FILENAME:"""
                response = self.client.chat.completions.create(
                    model="llama-3.3-70b-versatile",
                    messages=[{"role": "user", "content": title_prompt}],
                    temperature=0.1,
                    max_tokens=20
                )
                generated = response.choices[0].message.content.strip()
                # Clean up the AI output just in case
                title = re.sub(r'[^a-zA-Z0-9_]', '', generated.replace(' ', '_'))
            except Exception as e:
                print(f"⚠️ Title generation failed, using fallback: {e}")

                # Fallback extraction if LLM fails
                stopwords = {"give", "me", "a", "an", "the", "some", "generate", "create", "make", "write", "pdf", "docx", "as"}
                words = [w for w in re.findall(r'\b[a-zA-Z0-9]+', prompt_lower) if w not in stopwords]
                if words:
                    title = "_".join(words[:4]).title()

        if not title:
            title = "Document"

        print(f"📄 Generated document title: {title}")
        return {"type": file_type, "generate": True, "title": title}

    async def execute_documentation_task(self, prompt: str, files: list = None):
        """Execute documentation task using Groq"""
        print(f"\n{'='*60}")
        print(f"📥 DOCUMENTATION TASK RECEIVED")
        print(f"{'='*60}")
        print(f"Prompt: {prompt[:200]}...")

        start_time = time.time()

        try:
            # Decide mode: are we ANALYSING uploaded content, or CREATING a new document?
            has_uploaded_files = bool(files and any(
                not f.get('mime_type', '').startswith('image/') for f in files
            ))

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

            full_prompt = f"""{system_role}

User request: {prompt}"""

            result = describe_images(self.client, full_prompt, files)
            img_desc = result.strip().splitlines()[0][:200] if result else None

            # Text processing with Groq
            if not result:
                try:
                    response = self.client.chat.completions.create(
                        model=self.model,
                        messages=[{"role": "user", "content": full_prompt}],
                        temperature=0.3,
                        max_tokens=8000
                    )
                    result = response.choices[0].message.content
                except Exception as groq_err:
                    err_msg = str(groq_err)
                    print(f"   ⚠️ Groq generation failed: {err_msg}")

                    # 3. Third-layer fallback: Cerebras
                    if self.cerebras_client:
                        print(f"   🔄 Attempting Cerebras primary ({self.cerebras_model})...")
                        try:
                            c_response = self.cerebras_client.chat.completions.create(
                                model=self.cerebras_model,
                                messages=[{"role": "user", "content": full_prompt}],
                                temperature=0.3,
                                max_tokens=8000
                            )
                            result = c_response.choices[0].message.content
                            print("   ✅ Cerebras Cloud succeeded")
                        except Exception as c_err:
                            print(f"   ⚠️ Cerebras primary failed: {c_err}")

                    if not result:
                        # If it's a rate limit, provide a user-friendly error to prevent continuous retries
                        if "rate limit" in err_msg.lower() or "429" in err_msg.lower():
                            return {
                                "result": f"❌ **API Rate Limit Reached**\n\nThe LLM API (Groq) is currently rate-limited and cannot generate the heavy document right now. Please wait a few minutes and try again.\n\n`Detailed error: {err_msg[:150]}`",
                                "success": False,
                                "execution_time": time.time() - start_time,
                                "task_type": "documentation",
                                "validation_passed": True # Bypass retry loop to save remaining tokens
                            }
                        else:
                            raise groq_err
            execution_time = time.time() - start_time

            print(f"✅ Documentation task completed in {execution_time:.2f}s")
            print(f"Response length: {len(result)} characters\n")

            # Extract ONLY the user's actual message from the assembled prompt.
            # WorkerExecutor builds: "{context}\n\n{message}"
            # So the user's intent is always the LAST "\n\n"-delimited block.
            # This prevents words like "pdf" or "docx" inside an uploaded file's
            # content from falsely triggering file generation.
            parts = prompt.strip().rsplit("\n\n", 1)
            user_request_only = parts[-1].strip() if parts else prompt

            file_info = await self.detect_file_request(user_request_only, generate_title=False)
            print(f"🔍 File detection result: {file_info}")

            response_data = {
                "result": result,
                "success": True,
                "execution_time": execution_time,
                "task_type": "documentation"
            }

            # If an image was processed, pass back a brief description for the validator
            if img_desc:
                response_data["image_description"] = img_desc

            # Hard guard: if the user UPLOADED files, they are asking about those
            # files — not requesting a new document to be generated.
            # Only allow file generation if NO files were attached to the request.
            if files:
                file_info["generate"] = False

            if file_info["generate"]:
                # Save the body before asking for a title. Recovery uses the default
                # filename if that external call was interrupted.
                await self.save_checkpoint({"response": response_data, "format": file_info})
                titled = await self.detect_file_request(user_request_only)
                return await self.continue_checkpoint({"response": response_data, "format": titled})
            return response_data

        except Exception as e:
            execution_time = time.time() - start_time
            print(f"❌ Documentation task failed: {e}\n")
            return {
                "result": f"Error: {str(e)}",
                "success": False,
                "execution_time": execution_time,
                "task_type": "documentation"
            }


    async def resume_task(self, data):
        """Render from the saved model output without repeating the provider call."""
        response = data["response"]
        info = data["format"]
        try:
            buffer, filename, mime = await asyncio.to_thread(
                generate_file, response["result"], info["type"], info["title"]
            )
            response["file"] = {
                "filename": filename,
                "content": base64.b64encode(buffer.getvalue()).decode("ascii"),
                "mime_type": mime,
            }
        except Exception as exc:
            response["result"] += f"\n\n⚠️ File generation failed: {exc}"
            response["success"] = False
        return response


if __name__ == "__main__":
    worker = DocumentationWorker()
    worker.start()
