"""
Coding Worker for E.V.E. System - WITH FULL DOCUMENT PARSING
Specializes in: Programming, debugging, code generation, algorithms
Can read and process uploaded code files, documents, etc!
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
from prepared_worker import PreparedWorker

from openai import OpenAI



# Keywords that indicate an image generation task
IMAGE_KEYWORDS = [
    "generate image", "create image", "draw", "picture of", "image of",
    "generate a image", "create a image", "make image", "make a image",
    "illustration", "visualize", "sketch", "render image", "photo of",
    "generate picture", "create picture", "artwork", "design image",
    "generate an image", "create an image", "make an image", "an image of",
    "image showing", "picture showing", "photo showing",
    # Abbreviations
    "generate img", "create img", "make img", "img of",
    "generate pic", "create pic", "make pic", "pic of",
    "generate photo", "make photo"
]

class CodingWorker(PreparedWorker):
    def __init__(self):
        super().__init__(
            worker_id="Worker-Coding",
            specialization="coding",
            port=5001
        )
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            print("❌ No GROQ_API_KEY found! Coding worker will not function.")
            raise ValueError("Missing GROQ_API_KEY")
        from groq import Groq
        self.client = Groq(api_key=api_key)
        self.model = "llama-3.3-70b-versatile"
        self.api_provider = "groq"
        print(f"✅ Groq API initialized (model: {self.model})")
        print(f"   ⚡ Using Groq Llama 3.3 70B (100% FREE, NO MONTHLY CAPS)")

        self.nvidia_api_key = os.getenv("NVIDIA_API_KEY")
        if not self.nvidia_api_key:
            print("❌ No NVIDIA_API_KEY found! NVIDIA fallback will not function.")
        else:
            self.nvidia_base_url = "https://integrate.api.nvidia.com/v1"
            self.nvidia_model = "moonshotai/kimi-k2-instruct-0905"
            self.nvidia_client = OpenAI(base_url=self.nvidia_base_url, api_key=self.nvidia_api_key)
            print(f"✅ NVIDIA fallback initialized (model: {self.nvidia_model})")
        self.image_model = "flux"
        self.pollinations_api_key = os.getenv("POLLINATIONS_API_KEY")
        if self.pollinations_api_key:
            print(f"🎨 Image generation enabled (Pollinations: {self.image_model}) [Authenticated]")
        else:
            print(f"⚠️  POLLINATIONS_API_KEY not found! Image generation may fail.")
        print(f"📎 File processing enabled")
    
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
    
    async def generate_answer(self, prompt, files):
        return await self.execute_coding_task(prompt, files=files)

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
            
            print(f"🌐 Using Pollinations API with flux model...")
            
            # Pollinations authenticated API endpoint
            encoded_prompt = quote(clean_prompt)
            pollinations_url = f"https://gen.pollinations.ai/image/{encoded_prompt}?model=flux"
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
    
    async def execute_coding_task(self, prompt: str, files: list = None):
        """Execute coding task using Groq"""
        print(f"\n{'='*60}")
        print(f"🔥 CODING TASK RECEIVED")
        print(f"{'='*60}")
        print(f"Prompt: {prompt[:200]}...")
        
        start_time = time.time()
        
        system_instruction = """You are an elite senior software engineer and coding assistant. Your responses should be indistinguishable from a world-class developer's work.

RESPONSE STANDARDS:
- Answer DIRECTLY and COMPLETELY — no preamble, no "certainly!", no meta-commentary
- For code questions: explain the problem first (1-2 sentences), show the fix, explain WHY it works
- For code generation: write clean, production-quality code with comments on non-obvious parts
- Use proper markdown formatting: ```language for all code blocks
- If there are multiple approaches, briefly mention trade-offs
- Always point out edge cases or potential bugs the user should be aware of
- Be concise but thorough — aim for depth over length

CODE QUALITY RULES:
- Follow language best practices and idioms (PEP8 for Python, etc.)
- Use meaningful variable names, not single letters
- Handle errors where appropriate
- Do NOT generate PDF/document generation code — the backend handles that automatically

FORMAT:
- Short explanation → Code → Brief why-it-works note (when relevant)
- Use headers for multi-part answers
"""
        full_prompt = f"{system_instruction}\n\nUSER REQUEST:\n{prompt}"

        try:
            vision = describe_images(self.client, full_prompt, files)
        except Exception as exc:
            return {"success": False, "result": str(exc), "task_type": self.specialization}
        if vision:
            return {"success": True, "result": vision, "task_type": self.specialization,
                    "image_description": vision.strip().splitlines()[0][:200],
                    "execution_time": time.time() - start_time}

        # 2. Try Groq
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": system_instruction + """
⚠️ LIMITATIONS:
- I CANNOT access live data, APIs, or real-time information.
- My knowledge is from training data (cutoff: mid-2023).

When writing code:
- Provide well-structured, clean code with proper indentation
- Include helpful comments explaining key parts
- Add a brief explanation of how the code works
- Include example usage when appropriate
- Handle edge cases and add error handling where needed"""
                    },
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                max_tokens=8000,
                temperature=0.2
            )
            result = response.choices[0].message.content
            execution_time = time.time() - start_time
            print(f"✅ Coding task completed with Groq in {execution_time:.2f}s")
            return {
                "result": result,
                "success": True,
                "execution_time": execution_time,
                "task_type": "coding"
            }
        except Exception as e:
            print(f"❌ Groq failed: {e}\nTrying NVIDIA fallback...")
            # 3. Try NVIDIA fallback
            if hasattr(self, 'nvidia_client') and self.nvidia_api_key:
                try:
                    completion = self.nvidia_client.chat.completions.create(
                        model=self.nvidia_model,
                        messages=[{"role": "user", "content": full_prompt}],
                        temperature=0.6,
                        top_p=0.9,
                        max_tokens=8000,
                        stream=True
                    )
                    result = ""
                    for chunk in completion:
                        if not getattr(chunk, "choices", None):
                            continue
                        if chunk.choices[0].delta.content:
                            result += chunk.choices[0].delta.content
                    execution_time = time.time() - start_time
                    print(f"✅ Coding task completed with NVIDIA fallback in {execution_time:.2f}s")
                    return {
                        "result": result,
                        "success": True,
                        "execution_time": execution_time,
                        "task_type": "coding"
                    }
                except Exception as nvidia_error:
                    execution_time = time.time() - start_time
                    print(f"❌ NVIDIA fallback also failed: {nvidia_error}")
                    return {
                        "result": f"Error: {str(nvidia_error)}",
                        "success": False,
                        "execution_time": execution_time,
                        "task_type": "coding"
                    }
            else:
                execution_time = time.time() - start_time
                print(f"❌ No NVIDIA fallback available.")
                return {
                    "result": f"Error: {str(e)}",
                    "success": False,
                    "execution_time": execution_time,
                    "task_type": "coding"
                }


if __name__ == "__main__":
    worker = CodingWorker()
    worker.start()