"""
Intelligent Context Manager for E.V.E. Master
Uses AI to understand conversation flow and select relevant context
"""

from groq import Groq
from openai import OpenAI
import json
from datetime import datetime
from typing import List, Dict, Optional

try:
    from core.config import CEREBRAS_API_KEY, GROQ_API_KEY_2
except ImportError:
    CEREBRAS_API_KEY = None
    GROQ_API_KEY_2 = None


class ContextManager:
    """
    Intelligent context management using AI
    - Detects if query is continuation of previous conversation
    - Selects only RELEVANT previous messages
    - Filters noise, keeps what workers need
    """

    def __init__(self, groq_api_key: str):
        self.client = Groq(api_key=groq_api_key) if groq_api_key else None

        # Backup Groq Key2 — activated on rate-limit before Cerebras
        self.backup_client = Groq(api_key=GROQ_API_KEY_2) if GROQ_API_KEY_2 else None

        self.cerebras_client = None
        self.cerebras_model = "llama3.1-8b"
        _cbk = CEREBRAS_API_KEY
        if _cbk:
            try:
                self.cerebras_client = OpenAI(api_key=_cbk, base_url="https://api.cerebras.ai/v1")
            except Exception:
                pass

    def analyze_context_needs(self, current_message: str, conversation_history: List[Dict],
                               summary_context: str = "") -> Dict:
        """
        Use AI to determine:
        1. Is this a continuation of previous conversation?
        2. Which previous messages are relevant?
        3. What context should be sent to worker?
        summary_context: compressed text of older clusters (from ConversationSummariser)
        """

        if not self.client or not conversation_history:
            return {
                "is_continuation": False,
                "relevant_messages": [],
                "context_summary": "",
                "reasoning": "No AI or no history"
            }

        # Build analysis prompt
        prompt = self._build_context_analysis_prompt(current_message, conversation_history, summary_context)

        try:
            response = self.client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=200,
                temperature=0.1,
                response_format={"type": "json_object"}
            )

            result = json.loads(response.choices[0].message.content)

            # Extract relevant message indices
            relevant_indices = result.get("relevant_message_indices", [])

            # Get the actual messages — cast to int in case the LLM returns string indices
            relevant_messages = []
            for idx in relevant_indices:
                try:
                    idx = int(idx)
                except (TypeError, ValueError):
                    continue
                if 0 <= idx < len(conversation_history):
                    relevant_messages.append(conversation_history[idx])

            context_analysis = {
                "is_continuation": result.get("is_continuation", False),
                "relevant_messages": relevant_messages,
                "context_summary": result.get("context_summary", ""),
                "reasoning": result.get("reasoning", "AI analysis")
            }

            print(f"\n🔍 Context Analysis:")
            print(f"   Continuation: {context_analysis['is_continuation']}")
            print(f"   Relevant messages: {len(relevant_messages)}/{len(conversation_history)}")
            print(f"   Summary: {context_analysis['context_summary'][:100]}...")

            return context_analysis

        except Exception as e:
            err_str = str(e)
            print(f"   ⚠️ Context analysis failed: {err_str[:100]}")

            # Tier 2: Backup Groq Key2
            is_rate_limit = "429" in err_str or "rate_limit" in err_str.lower()
            if is_rate_limit and self.backup_client:
                try:
                    print("   🔄 Context manager switching to backup Groq key (Key2)...")
                    response = self.backup_client.chat.completions.create(
                        model="llama-3.3-70b-versatile",
                        messages=[{"role": "user", "content": prompt}],
                        max_tokens=200,
                        temperature=0.1,
                        response_format={"type": "json_object"}
                    )
                    result = json.loads(response.choices[0].message.content)
                    relevant_indices = result.get("relevant_message_indices", [])
                    relevant_messages = [
                        conversation_history[int(idx)] for idx in relevant_indices
                        if 0 <= int(idx) < len(conversation_history)
                    ]
                    return {
                        "is_continuation": result.get("is_continuation", False),
                        "relevant_messages": relevant_messages,
                        "context_summary": result.get("context_summary", ""),
                        "reasoning": result.get("reasoning", "Backup Groq Key2 analysis")
                    }
                except Exception as k2_err:
                    print(f"   ⚠️  Backup key (Key2) context analysis failed: {str(k2_err)[:100]}")

            # Tier 3: Cerebras fallback for context analysis
            if self.cerebras_client:
                try:
                    resp = self.cerebras_client.chat.completions.create(
                        model=self.cerebras_model,
                        messages=[{"role": "user", "content": prompt}],
                        max_tokens=200,
                        temperature=0.1,
                    )
                    result = json.loads(resp.choices[0].message.content)
                    relevant_indices = result.get("relevant_message_indices", [])
                    relevant_messages = [
                        conversation_history[idx] for idx in relevant_indices
                        if 0 <= idx < len(conversation_history)
                    ]
                    return {
                        "is_continuation": result.get("is_continuation", False),
                        "relevant_messages": relevant_messages,
                        "context_summary": result.get("context_summary", ""),
                        "reasoning": result.get("reasoning", "Cerebras fallback")
                    }
                except Exception as c_err:
                    print(f"   ⚠️ Context Cerebras fallback failed: {c_err}")
            # Final fallback — treat as new request (safe default)
            return {
                "is_continuation": False,
                "relevant_messages": [],
                "context_summary": "Analysis unavailable - treating as new request",
                "reasoning": "Error in AI analysis, defaulting to safe mode"
            }

    def _build_context_analysis_prompt(self, current_message: str, history: List[Dict],
                                        summary_context: str = "") -> str:
        """Build prompt for AI to analyze context needs"""

        # Inject summary of older clusters so AI can reason about the full thread
        summary_block = ""
        if summary_context and summary_context.strip():
            summary_block = f"\nEARLIER CONVERSATION (summarised — do NOT re-ask the user about these):\n{summary_context.strip()}\n"

        # Format conversation history for AI
        history_text = ""
        for i, msg in enumerate(history[-6:]):  # Last 6 messages
            role = msg.get('role', 'unknown')
            content = msg.get('content', '')[:120]  # Truncate to 120 chars
            history_text += f"\n[{i}] {role.upper()}: {content}"

        prompt = f"""Decide if the current message continues the previous conversation or is a new unrelated topic.

CURRENT MESSAGE: "{current_message}"
{summary_block}
RECENT HISTORY:{history_text}

RULES:
- CONTINUATION: uses "it/this/that", asks follow-up, builds on previous work, references prior discussion
- NEW REQUEST: completely different topic, no logical link to history

Respond with JSON only:
{{"is_continuation": true/false, "relevant_message_indices": [0,1], "context_summary": "one sentence why", "reasoning": "brief"}}"""

        return prompt

    def build_context_for_worker(self, current_message: str, relevant_messages: List[Dict],
                                  file_context: str = "") -> str:
        """
        Build context string to send to worker
        Includes only relevant previous messages
        """

        if not relevant_messages and not file_context:
            return ""

        context_parts = []

        # Add file context if exists
        if file_context:
            context_parts.append(f"📎 FILES PROVIDED:\n{file_context}")

        # Add relevant conversation context
        if relevant_messages:
            context_parts.append("\n💬 RELEVANT CONVERSATION CONTEXT:")
            for msg in relevant_messages:
                role = msg.get('role', 'unknown')
                content = msg.get('content', '')
                context_parts.append(f"\n{role.upper()}: {content}")
            context_parts.append(f"\n{'─'*60}")

        # NOTE: Do NOT append current_message here — WorkerExecutor.execute() appends
        # it as `message` separately so workers receive the focused sub-prompt, not the
        # global original query.

        return "\n".join(context_parts)

    def get_smart_context(self, current_message: str, conversation_history: List[Dict],
                         file_context: str = "", summary_context: str = "") -> tuple[str, Dict]:
        """
        Main method: Analyze context needs and build smart context for worker.
        file_context   : raw file text (already includes summary when called from master).
        summary_context: separate summary string forwarded to the analysis AI so it
                         can reason about older clusters when deciding relevance.
        Returns:
            (context_string, analysis_info)
        """

        # Analyze what context is needed — AI sees the summary as background
        analysis = self.analyze_context_needs(current_message, conversation_history, summary_context)

        # Build context string with only relevant messages
        # file_context already contains summary + raw files (effective_file_context)
        context_string = self.build_context_for_worker(
            current_message,
            analysis["relevant_messages"],
            file_context
        )

        return context_string, analysis


# =============================================================================
# CONVERSATION MEMORY  (one rolling summary per conversation, always updated)
# =============================================================================

class ConversationMemory:
    """
    Thread-based conversation memory.

    Each distinct topic within a conversation gets its own row in context_data:
      conversation_id  — ties all threads to one chat
      thread_id        — unique ID per topic cluster  (e.g. "thread_1720000001")
      topic_label      — short human-readable label   (e.g. "Python sorting algorithm")
      message_start_id — message_id of the first turn in this thread
      message_end_id   — message_id of the latest turn in this thread

    Every AI turn:
      1. check_and_match_thread() — which existing thread does the message belong to?
                                     Returns (thread_id, topic_label) or (None, new_label)
                                     for a brand-new topic.
      2. If matched        → inject that thread's summary as context, then update_thread()
         If new topic      → no prior context injected,                then create_thread()
    """

    def __init__(self, groq_api_key: str):
        self.client = Groq(api_key=groq_api_key) if groq_api_key else None

        # Backup Groq Key2 — activated on rate-limit before Cerebras
        self.backup_client = Groq(api_key=GROQ_API_KEY_2) if GROQ_API_KEY_2 else None

        self.cerebras_client = None
        self.cerebras_model = "llama3.1-8b"
        _cbk = CEREBRAS_API_KEY
        if _cbk:
            try:
                self.cerebras_client = OpenAI(api_key=_cbk, base_url="https://api.cerebras.ai/v1")
            except Exception:
                pass

    # ------------------------------------------------------------------
    # HELPERS
    # ------------------------------------------------------------------

    @staticmethod
    def _thread_summary_text(thread_row: Dict) -> str:
        """Extract the 'summary' field from a context_data DB row."""
        try:
            data = json.loads(thread_row['context_data'])
            return data.get('summary', '').strip()
        except Exception:
            return ''

    @staticmethod
    def format_thread_for_context(thread_row: Dict) -> str:
        """
        Render a single thread row as a context string for injection into the prompt.
        """
        label   = thread_row.get('topic_label') or 'Previous topic'
        summary = ConversationMemory._thread_summary_text(thread_row)
        if not summary:
            return ''
        return (
            f"[Context — {label}]\n"
            f"{summary}\n"
        )

    # ------------------------------------------------------------------
    # THREAD ROUTING
    # ------------------------------------------------------------------

    def check_and_match_thread(
        self,
        user_message: str,
        threads: List[Dict]
    ) -> tuple:
        """
        Decide whether the new message continues an existing thread or starts a new one.

        Returns:
            (thread_id: str | None, topic_label: str)
            - thread_id is None → new topic; topic_label is the suggested label for that new thread
            - thread_id is set  → matched existing thread; topic_label is its stored label
        """
        if not threads:
            # No threads yet — always new
            return (None, self._generate_topic_label(user_message))

        if not self.client:
            # Fallback: treat as continuation of the most recent thread
            row = threads[0]
            return (row.get('thread_id'), row.get('topic_label', 'general'))

        # Build a concise map of existing threads for the AI
        thread_descriptions = []
        for t in threads:
            tid     = t.get('thread_id', '')
            label   = t.get('topic_label', 'unknown')
            summary = self._thread_summary_text(t)[:300]
            thread_descriptions.append(
                f'  - thread_id: "{tid}"\n    topic: "{label}"\n    summary: "{summary}"'
            )
        threads_block = "\n".join(thread_descriptions)

        prompt = f"""You are a context router for a chat system.

EXISTING CONVERSATION THREADS:
{threads_block}

NEW USER MESSAGE:
{user_message}

Decide:
A) Does the new message continue or refer to one of the existing threads?
B) Or is it a completely new, unrelated topic?

Answer with JSON only.
If it matches an existing thread:
{{"matched": true, "thread_id": "<exact thread_id from above>", "topic_label": "<exact topic from above>"}}
If it is a new topic:
{{"matched": false, "thread_id": null, "topic_label": "<short 3-6 word label for the new topic>"}}"""

        try:
            resp = self.client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=100,
                temperature=0.1,
                response_format={"type": "json_object"}
            )
            result = json.loads(resp.choices[0].message.content)
            if result.get('matched'):
                tid   = result.get('thread_id', '')
                label = result.get('topic_label', 'general')
                print(f"   🔎 Thread matched: [{label}] (id={tid})")
                return (tid, label)
            else:
                new_label = result.get('topic_label') or self._generate_topic_label(user_message)
                print(f"   🆕 New thread topic: [{new_label}]")
                return (None, new_label)
        except Exception as e:
            err_str = str(e)
            print(f"   ⚠️  Thread match failed: {err_str[:150]}")

            is_rate_limit = "429" in err_str or "rate_limit" in err_str.lower()
            if is_rate_limit and self.backup_client:
                try:
                    print("   🔄 Thread matching switching to backup Groq key (Key2)...")
                    resp = self.backup_client.chat.completions.create(
                        model="llama-3.3-70b-versatile",
                        messages=[{"role": "user", "content": prompt}],
                        max_tokens=100,
                        temperature=0.1,
                        response_format={"type": "json_object"}
                    )
                    result = json.loads(resp.choices[0].message.content)
                    if result.get('matched'):
                        tid   = result.get('thread_id', '')
                        label = result.get('topic_label', 'general')
                        print(f"   🔎 Thread matched via Key2: [{label}] (id={tid})")
                        return (tid, label)
                    else:
                        new_label = result.get('topic_label') or self._generate_topic_label(user_message)
                        print(f"   🆕 New thread topic via Key2: [{new_label}]")
                        return (None, new_label)
                except Exception as k2_err:
                    print(f"   ⚠️  Backup key (Key2) thread match failed: {str(k2_err)[:100]}")

            print(f"   ⚠️  Treating as new thread due to AI failure")
            return (None, self._generate_topic_label(user_message))
    def _generate_topic_label(self, user_message: str) -> str:
        """Quick (no-AI) fallback: derive a topic label from the first few words."""
        words = user_message.strip().split()
        label = ' '.join(words[:6])
        return label[:100] if label else 'general'

    # ------------------------------------------------------------------
    # THREAD WRITE OPERATIONS
    # ------------------------------------------------------------------

    def _build_updated_summary(
        self,
        user_message: str,
        ai_response: str,
        previous_summary: str = ''
    ) -> str:
        """Call Groq to produce an updated summary paragraph."""
        if not self.client:
            return ''

        prev_block = (
            f"EXISTING SUMMARY (keep relevant parts):\n{previous_summary.strip()}\n\n"
            if previous_summary and previous_summary.strip()
            else "EXISTING SUMMARY: (none yet — first turn of this thread)\n\n"
        )

        prompt = f"""{prev_block}LATEST EXCHANGE:
USER: {user_message[:250]}
ASSISTANT: {ai_response[:350]}

Write a concise updated summary (2-4 sentences) that:
1. Preserves key points from the existing summary.
2. Captures what was asked and answered in the latest exchange.
3. Will help the AI understand this topic thread later.

Updated summary:"""

        try:
            resp = self.client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=200,
                temperature=0.3
            )
            return resp.choices[0].message.content.strip()
        except Exception as e:
            err_str = str(e)
            print(f"   ⚠️  Summary generation failed: {err_str[:150]}")

            is_rate_limit = "429" in err_str or "rate_limit" in err_str.lower()

            # Tier 2: Backup Groq Key2 on rate-limit
            if is_rate_limit and self.backup_client:
                try:
                    print("   🔄 Summary generation switching to backup Groq key (Key2)...")
                    resp = self.backup_client.chat.completions.create(
                        model="llama-3.3-70b-versatile",
                        messages=[{"role": "user", "content": prompt}],
                        max_tokens=200,
                        temperature=0.3
                    )
                    print("   ✅ Summary generation via Key2 successful")
                    return resp.choices[0].message.content.strip()
                except Exception as k2_err:
                    print(f"   ⚠️  Backup key (Key2) summary generation failed: {str(k2_err)[:100]}")

            # Tier 3: Cerebras last resort
            if self.cerebras_client:
                try:
                    print("   🔄 Summary generation switching to Cerebras fallback...")
                    c_resp = self.cerebras_client.chat.completions.create(
                        model=self.cerebras_model,
                        messages=[{"role": "user", "content": prompt}],
                        max_tokens=200,
                        temperature=0.3
                    )
                    return c_resp.choices[0].message.content.strip()
                except Exception as c_err:
                    print(f"   ⚠️  Summary Cerebras fallback failed: {c_err}")

            return previous_summary  # keep old summary on total failure

    def update_thread(
        self,
        conversation_id: str,
        user_id: int,
        thread_id: str,
        topic_label: str,
        user_message: str,
        ai_response: str,
        message_end_id: int = None,
        previous_summary: str = ''
    ) -> bool:
        """
        Update an existing thread's summary row.
        Called when check_and_match_thread() returns a matched thread_id.
        """
        new_summary = self._build_updated_summary(user_message, ai_response, previous_summary)
        if not new_summary:
            return False

        payload = json.dumps({
            "summary":       new_summary,
            "topic_label":   topic_label,
            "updated_at":    datetime.utcnow().isoformat()
        })

        from core.database import store_conversation_summary
        ctx_id = store_conversation_summary(
            conversation_id = conversation_id,
            user_id         = user_id,
            summary_json    = payload,
            thread_id       = thread_id,
            topic_label     = topic_label,
            message_end_id  = message_end_id
        )
        if ctx_id > 0:
            print(f"   📝 Thread [{topic_label}] updated (context_id={ctx_id})")
            return True
        return False

    def create_thread(
        self,
        conversation_id: str,
        user_id: int,
        topic_label: str,
        user_message: str,
        ai_response: str,
        message_start_id: int = None,
        message_end_id: int = None
    ) -> bool:
        """
        Create a brand-new thread row for a new topic.
        Called when check_and_match_thread() returns thread_id=None.
        """
        new_summary = self._build_updated_summary(user_message, ai_response)
        if not new_summary:
            return False

        import time as _time
        thread_id = f"thread_{int(_time.time())}_{conversation_id[-6:]}"

        payload = json.dumps({
            "summary":       new_summary,
            "topic_label":   topic_label,
            "updated_at":    datetime.utcnow().isoformat()
        })

        from core.database import store_conversation_summary
        ctx_id = store_conversation_summary(
            conversation_id  = conversation_id,
            user_id          = user_id,
            summary_json     = payload,
            thread_id        = thread_id,
            topic_label      = topic_label,
            message_start_id = message_start_id,
            message_end_id   = message_end_id
        )
        if ctx_id > 0:
            print(f"   🆕 Thread [{topic_label}] created (context_id={ctx_id}, thread_id={thread_id})")
            return True
        return False
