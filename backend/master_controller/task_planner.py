"""
Task Planner for E.V.E. Master v9.0
Breaks complex tasks into steps with explicit dependencies.

FIXED:
- Import path made resilient: tries 'core.config' first, falls back to env var
- Fast-path image detection unchanged (correct)
- Added 'analysis' to valid_types (was missing in original aliases)
"""

from groq import Groq
from openai import OpenAI
import json
from execution_graph import parse_steps
import os
from typing import List, Dict, Optional

try:
    from core.config import GROQ_API_KEY, GROQ_API_KEY_2, CEREBRAS_API_KEY
except ImportError:
    GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
    GROQ_API_KEY_2 = os.getenv("GROQ_API_KEY_2", "")
    CEREBRAS_API_KEY = os.getenv("CEREBRAS_API_KEY", "")


class TaskPlanner:
    """
    Intelligent task planning system.
    Breaks complex tasks into typed execution steps.
    """

    def __init__(self, groq_api_key: str):
        self.client = Groq(api_key=groq_api_key) if groq_api_key else None

        # Backup Groq client — second account, same model, activated on 429
        self.backup_client = Groq(api_key=GROQ_API_KEY_2) if GROQ_API_KEY_2 else None
        if self.backup_client:
            print("   ✅ TaskPlanner: backup Groq key loaded (Key2)")

        self.cerebras_client = None
        self.cerebras_model = "llama3.1-8b"
        if CEREBRAS_API_KEY:
            try:
                self.cerebras_client = OpenAI(
                    api_key=CEREBRAS_API_KEY,
                    base_url="https://api.cerebras.ai/v1",
                )
            except Exception:
                pass

    # =========================================================================
    # MAIN PLANNING
    # =========================================================================

    def plan_task(self, message: str, files: List[Dict] = None) -> Dict:
        """
        Break a task into execution steps.
        Returns: {"steps": [...], "is_multi_step": bool, "reasoning": str}
        """
        if not self.client:
            return {
                "steps": ["general"],
                "is_multi_step": False,
                "reasoning": "No AI planner available — single step",
            }

        # Fast-path: image requests (generate/create/draw) → image_generation worker
        if self._is_image_request(message):
            print("\n📋 TASK PLAN (fast-path):")
            print("   Steps: image_generation")
            print("   Reason: Explicit image generation request")
            return {
                "steps": ["image_generation"],
                "is_multi_step": False,
                "reasoning": "User wants to generate an image",
            }

        # Fast-path: image file attached + design/code/build request → coding only
        # Image attachments require a vision-enabled worker.
        # No need to route through analysis first.
        if files and any(f.get('mime_type', '').startswith('image/') for f in files):
            design_keywords = [
                'design', 'build', 'clone', 'replicate', 'recreate', 'code', 'page',
                'webpage', 'website', 'ui', 'similar', 'like this', 'like the', 'same as'
            ]
            msg_lower = message.lower()
            if any(kw in msg_lower for kw in design_keywords):
                print("\n📋 TASK PLAN (fast-path):")
                print("   Steps: coding")
                print("   Reason: Image attached with design/code request — routing directly to vision-capable coding worker")
                return {
                    "steps": ["coding"],
                    "is_multi_step": False,
                    "reasoning": "Image file attached with a design/code request — sending directly to coding worker which has vision",
                }
            

        # Fast-path: non-image file attached + analysis/summary request → analysis worker
        # (saves LLM tokens and prevents wrong routing to documentation)
        _ANALYSIS_KEYWORDS = [
            'summarise', 'summarize', 'summary', 'brief me', 'brief',
            'explain', 'what does', 'what is in', 'what does this', 'read this',
            'analyze it', 'analyse it', 'analyze the', 'analyse the',
            'tell me about', 'what does the file', 'what does the document',
        ]
        has_non_image_files = files and any(
            not f.get('mime_type', '').startswith('image/') for f in files
        )
        if has_non_image_files:
            msg_lower = message.lower()
            if any(kw in msg_lower for kw in _ANALYSIS_KEYWORDS):
                print("\n[*] TASK PLAN (fast-path):")
                print("   Steps: analysis")
                print("   Reason: Non-image file attached with summarize/explain request — routing to analysis")
                return {
                    "steps": ["analysis"],
                    "is_multi_step": False,
                    "reasoning": "User uploaded a file and wants it summarized or explained",
                }

        # Fast-path: PDF/DOCX keyword detection (no LLM needed, always reliable)
        # But skip the fast-path if the user ALSO wants research/analysis or coding
        # Let the LLM planner decide to run ["analysis", "documentation"] or ["coding", "documentation"].
        _COMPLEX_KEYWORDS = [
            'analyse', 'analyze', 'analys', 'analyz', 'research', 'investigate', 'study',
            'breakdown', 'break down', 'explore', 'deep dive', 'deep-dive',
            'code', 'script', 'function', 'program', 'prgm', 'build', 'develop', 'app',
            'python', 'java', 'c++', 'c#', 'javascript', 'typescript', 'sql', 'react'
        ]
        needs_complex_routing = any(kw in message.lower() for kw in _COMPLEX_KEYWORDS)
        if self._is_document_request(message) and not has_non_image_files and not needs_complex_routing:
            print("\n[*] TASK PLAN (fast-path):")
            print("   Steps: documentation")
            print("   Reason: PDF/DOCX keyword detected in message (no file uploaded)")
            return {
                "steps": ["documentation"],
                "is_multi_step": False,
                "reasoning": "User wants a PDF/DOCX document",
            }

        prompt = self._build_planning_prompt(message, files)

        try:
            response = self.client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=400,   # step_prompts JSON needs 250-350 tokens
                temperature=0.1,
                response_format={"type": "json_object"},
            )
            result = json.loads(response.choices[0].message.content)
            return self._parse_plan_result(result)

        except Exception as e:
            err_str = str(e)
            print(f"⚠️  Planning error: {err_str[:100]}")

            # ── TIER 2: Backup Groq key (same model, different account) ──────
            is_rate_limit = "429" in err_str or "rate_limit" in err_str.lower()
            if is_rate_limit and self.backup_client:
                try:
                    print("   🔄 Planner switching to backup Groq key (Key2)...")
                    response = self.backup_client.chat.completions.create(
                        model="llama-3.3-70b-versatile",
                        messages=[{"role": "user", "content": prompt}],
                        max_tokens=400,
                        temperature=0.1,
                        response_format={"type": "json_object"},
                    )
                    result = json.loads(response.choices[0].message.content)
                    print("   ✅ Backup Groq key succeeded")
                    return self._parse_plan_result(result)
                except Exception as k2_err:
                    print(f"   ⚠️  Backup Groq key (Key2) failed: {str(k2_err)[:100]}")

            # ── TIER 3: Cerebras last resort ──────────────────────────────────
            if self.cerebras_client:
                try:
                    print("   🔄 Planner using Cerebras fallback...")
                    c_resp = self.cerebras_client.chat.completions.create(
                        model=self.cerebras_model,
                        messages=[{"role": "user", "content": prompt}],
                        max_tokens=400,   # must match Groq limit — step_prompts needs space
                        temperature=0.1,
                    )
                    result = json.loads(c_resp.choices[0].message.content)
                    return self._parse_plan_result(result)
                except Exception as c_err:
                    print(f"   ⚠️  Cerebras planner failed: {c_err}")
            return self._default_plan()

    # =========================================================================
    # RESULT PARSING
    # =========================================================================

    def _parse_plan_result(self, result: Dict) -> Dict:
        """Validate and normalise the plan dict returned by an LLM."""
        if not isinstance(result, dict):
            return self._default_plan()

        valid_types = {
            "coding", "documentation", "analysis",
            "general", "image_generation"
        }
        if "graph" in result:
            try:
                graph = parse_steps(result["graph"], valid_types)
            except ValueError as exc:
                print(f"Planner returned an invalid dependency graph: {exc}")
            else:
                return {
                    "steps": [step.capability for step in graph],
                    "graph": graph,
                    "is_multi_step": len(graph) > 1,
                    "step_prompts": {step.capability: step.prompt for step in graph},
                    "reasoning": result.get("reasoning", "AI task planning"),
                }
        if not isinstance(result.get("steps"), list):
            return self._default_plan()
        type_aliases = {
            "code": "coding", "programming": "coding", "development": "coding",
            "doc": "documentation", "docs": "documentation", "writing": "documentation",
            "analyze": "analysis", "research": "analysis", "data": "analysis",
            "image": "image_generation", "picture": "image_generation",
            "draw": "image_generation", "generate_image": "image_generation",
            "img": "image_generation", "pic": "image_generation",
        }

        valid_steps = []
        for step in result["steps"][:3]:
            if not isinstance(step, str):
                continue
            s = step.lower().strip()
            s = type_aliases.get(s, s)
            if s in valid_types:
                valid_steps.append(s)

        if not valid_steps:
            valid_steps = ["general"]

        # Safely extract and map step sub-prompts
        raw_prompts = result.get("step_prompts", {})
        if not isinstance(raw_prompts, dict):
            raw_prompts = {}
        step_prompts = {}
        for step in valid_steps:
            # Fallback if the LLM didn't provide a specific prompt for this step
            prompt_for_step = raw_prompts.get(step, f"Take care of the {step} part of the user's request.")
            if isinstance(prompt_for_step, str) and prompt_for_step.strip():
                step_prompts[step] = prompt_for_step

        plan = {
            "steps": valid_steps,
            "step_prompts": step_prompts,
            "is_multi_step": len(valid_steps) > 1,
            "reasoning": result.get("reasoning", "AI task planning"),
        }
        arrow = " \u2192 "
        print(f"\n[*] TASK PLAN:")
        print(f"   Steps:      {arrow.join(plan['steps'])}")
        print(f"   Multi-step: {plan['is_multi_step']}")
        print(f"   Reason:     {plan['reasoning']}")
        return plan

    # =========================================================================
    # IMAGE DETECTION
    # =========================================================================

    _IMAGE_PHRASES = [
        "generate image", "generate an image", "generate a image",
        "create image", "create an image", "create a image",
        "make image", "make an image", "make a image",
        "draw a", "draw an", "draw me",
        "generate img", "create img", "make img",
        "generate pic", "create pic", "make pic",
        "generate photo", "create photo", "make photo",
        "generate picture", "create picture", "make picture",
        "image of", "picture of", "photo of",
        "render image", "render a", "visualize",
        "show me a picture", "show me an image",
    ]

    def _is_image_request(self, message: str) -> bool:
        """Return True if the message clearly requests image generation."""
        msg = message.lower()
        return any(phrase in msg for phrase in self._IMAGE_PHRASES)

    _DOC_PHRASES = [
        "generate pdf", "create pdf", "make pdf", "pdf on ", "pdf about ", "a pdf",
        "generate docx", "create docx", "make docx", "docx on ", "docx about ", "a docx",
        "word document", "generate document", "create document"
    ]

    def _is_document_request(self, message: str) -> bool:
        """Return True if the message clearly requests PDF/DOCX generation."""
        import re
        msg = message.lower()
        # Direct regex match for word boundaries catches "as pdf", "a pdf", etc.
        if re.search(r'\b(pdf|docx)\b', msg):
            return True
        return any(phrase in msg for phrase in self._DOC_PHRASES)

    # =========================================================================
    # PROMPT
    # =========================================================================

    def _build_planning_prompt(self, message: str, files: List[Dict]) -> str:
        file_context = ""
        if files:
            types = [f.get("filename", "").split(".")[-1] for f in files]
            file_context = f"\n\nAttached files: {len(files)} ({', '.join(types)})"

        return f"""You are a smart task planner. Understand what the user REALLY wants and break it into logical steps.

USER REQUEST: "{message}"{file_context}

STEP CATEGORIES:
- "coding"           → Creating/fixing/working with programs or code
- "documentation"    → Writing explanatory content, reports, guides, documents
- "analysis"         → Researching, analyzing, comparing, or evaluating information
- "image_generation" → Generating, creating, drawing, or rendering ANY image/picture/photo/artwork
- "general"          → Other tasks

CRITICAL — IMAGE ATTACHMENTS:
If the user has attached an IMAGE file in the request, and they want to code/build/clone/design a page similar to it:
- Use ONLY ["coding"] — the coding worker can directly see and understand the image.
- Do NOT add "analysis" as a prior step. The coding worker handles vision natively.

CRITICAL — IMAGE GENERATION:
ANY request to generate, create, draw, make, or render an image/picture/photo/artwork MUST use
"image_generation" — NEVER "coding", even if it sounds like code could produce it.
The user wants an actual image, not code that would generate one.

CRITICAL — DOCUMENT GENERATION (PDF/DOCX):
If the user asks for a simple text PDF about a topic, use ["documentation"] ONLY.
HOWEVER, if the user explicitly asks for BOTH code/analysis AND a PDF (e.g., "write Python code for X AND put it in a PDF", or "analyse X and make a PDF"), you MUST use a multi-step plan: ["coding", "documentation"] or ["analysis", "documentation"].
The documentation worker is NOT a coder or a deep analyst. It only formats text. You must route to "coding" or "analysis" FIRST if the content requires heavy lifting before formatting.

CRITICAL — FILE ANALYSIS (summarize/explain/read an uploaded file):
When the user uploads a file (pdf, docx, txt, etc.) and asks to "summarise", "summarize", "explain", "what does this say", "analyze it", "brief me", "read this" — route to ["analysis"].
The "documentation" step is ONLY for creating a NEW document from scratch.
Do NOT route file summarization or explanation tasks to "documentation".

PLANNING RULES:
1. DEFAULT to SINGLE STEP — most requests need just one type of work.
2. Use MULTIPLE STEPS only when the user explicitly wants multiple DIFFERENT output types or heavy lifting before formatting.
3. Maximum 3 steps.

Examples:
- "write code and a report"                   → ["coding", "documentation"]
- "analyze data and write report"             → ["analysis", "documentation"]
- "write code to analyze"                     → ["coding"]  (single — just code)
- "generate an image of a cat"               → ["image_generation"]
- "research X and write about it"            → ["analysis", "documentation"]
- "code a page like this [image]"            → ["coding"]  (single — vision coding)
- "explain this code [image]"               → ["coding"]  (single — vision coding)
- "pdf about sorting algorithms"            → ["documentation"]  (single - simple topic)
- "give me a pdf with python code for X"    → ["coding", "documentation"] (multi-step - needs code first)
- "analyze X and make it a pdf"             → ["analysis", "documentation"] (multi-step - needs research first)
- "summarise this [docx file]"              → ["analysis"]  (single — analyzing uploaded file)
- "what does this file say [pdf file]"      → ["analysis"]  (single — reading uploaded file)
- "write code for fibonacci and a pdf about it" → ["coding", "documentation"]

Use unique step IDs. Add a dependency only when a step needs another step's output.
Coding and analysis can run independently when each has all its inputs already.
For a report that combines their outputs, have the report depend on both.

Respond with JSON in this shape:
{{
  "graph": [
    {{"id": "first", "type": "analysis", "prompt": "Specific instruction", "depends_on": []}},
    {{"id": "second", "type": "documentation", "prompt": "Specific instruction", "depends_on": ["first"]}}
  ],
  "reasoning": "what the user wants to accomplish"
}}"""

    # =========================================================================
    # HELPERS
    # =========================================================================

    def _default_plan(self) -> Dict:
        return {
            "steps": ["general"],
            "step_prompts": {"general": ""},
            "is_multi_step": False,
            "reasoning": "Default single-step plan",
        }

    def should_continue_to_next_step(
        self, current_step: int, total_steps: int, current_result: str
    ) -> bool:
        """
        Return False only for definitive hard failures (exceptions, blank output).
        Courtesy disclaimers from non-final workers (e.g. "I cannot generate PDF") must
        NOT halt the pipeline — those are expected side-effects of a focused sub-prompt.
        """
        # Only halt on truly catastrophic / blank outputs
        result_stripped = current_result.strip()
        if not result_stripped:
            print(f"   ⚠️  Step {current_step + 1} returned empty output — halting")
            return False

        # Definitive failure phrases that indicate the worker completely crashed
        hard_failure_indicators = [
            "unhandled exception",
            "traceback (most recent call last)",
            "internal server error",
            "worker error:",
            "worker timeout",
        ]
        result_lower = result_stripped.lower()[:300]
        for indicator in hard_failure_indicators:
            if indicator in result_lower:
                print(f"   ⚠️  Step {current_step + 1} hard failure detected — halting")
                return False

        if current_step < total_steps - 1:
            print(f"   ✅ Step {current_step + 1}/{total_steps} done — continuing")
        else:
            print(f"   ✅ Final step {current_step + 1}/{total_steps} done")

        return True


# =============================================================================
# SELF-TEST
# =============================================================================

if __name__ == "__main__":
    print("\n" + "=" * 60)
    print("Testing Task Planner")
    print("=" * 60)

    planner = TaskPlanner(GROQ_API_KEY)

    test_tasks = [
        "Write a Python function to calculate fibonacci",
        "Create a sorting algorithm and document how it works",
        "Debug this code and explain the fix",
        "Hello, how are you?",
        "Analyze sales data and write a summary report",
        "Generate an image of a sunset",
        "Create a picture of a mountain",
        "Draw a cat sitting on a mat",
        "Make an image of a futuristic city",
    ]

    for task in test_tasks:
        print(f"\n📝 Task: {task}")
        plan = planner.plan_task(task)
        print(f"   → {plan['steps']} — {plan['reasoning']}")

    print("\n" + "=" * 60)
