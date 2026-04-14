"""
app/agent/llm.py

OpenAI-based LLM service.

FIXES applied:
  1. INTENT_EXTRACTION_PROMPT now extracts ALL fields (specialty, date, time,
     location, gender_pref, urgency, raw_complaint) — not just action/id.
  2. Conversation history is properly threaded into extract_intent.
  3. generate_response builds a richer, context-aware prompt so the reply
     includes doctor name, hospital, time — not just "Your appointment is confirmed."
  4. Graceful fallback if OPENAI_API_KEY is missing (no crash at startup).
"""

import json
import re
from typing import Optional, List, Dict

from app.agent.schemas import ExtractedIntent, UrgencyLevel
from app.utils.config import settings
from app.utils.logger import get_logger

logger = get_logger(__name__)


# ── System prompts ─────────────────────────────────────────────────────────────

INTENT_EXTRACTION_PROMPT = """
You are an AI assistant for a healthcare appointment booking system in India.
Extract the patient's intent from their message and return ONLY valid JSON.

RULES:
1. "action" must be EXACTLY one of: "book", "cancel", "reschedule", "query"
2. All field values must be strings or integers — never null for required fields.
3. "appointment_id" must be an integer if mentioned; omit if not.
4. "urgency" must be one of: "low", "normal", "high", "critical".
   Use "critical" only for chest pain, difficulty breathing, stroke symptoms.
5. "specialty" should be a medical specialty like "cardiology", "dermatology",
   "neurology", "orthopedics", "general", "gynecology", "ophthalmology", etc.
6. If the message is ambiguous and you cannot determine the action, set
   "needs_clarification": true and provide a "clarification_question".

OUTPUT SCHEMA (return ALL applicable fields):
{
  "action": "book" | "cancel" | "reschedule" | "query",
  "specialty": "string or null",
  "urgency": "low" | "normal" | "high" | "critical",
  "preferred_date": "string like 'tomorrow', 'this Thursday', 'next week' or null",
  "preferred_time": "string like 'morning', 'afternoon', '9am' or null",
  "location": "city name or null",
  "gender_pref": "male" | "female" | null,
  "raw_complaint": "patient's own words describing their problem, or null",
  "appointment_id": integer or omit,
  "confidence": 0.0-1.0,
  "needs_clarification": false,
  "clarification_question": null
}

EXAMPLES:

Input: "I need to see a heart doctor tomorrow morning"
Output: {"action":"book","specialty":"cardiology","urgency":"normal","preferred_date":"tomorrow","preferred_time":"morning","raw_complaint":"need to see a heart doctor","confidence":0.95,"needs_clarification":false}

Input: "Book appointment with female dermatologist next Monday"
Output: {"action":"book","specialty":"dermatology","urgency":"normal","preferred_date":"next Monday","gender_pref":"female","raw_complaint":"need a female dermatologist","confidence":0.9,"needs_clarification":false}

Input: "Cancel appointment 7"
Output: {"action":"cancel","appointment_id":7,"urgency":"normal","confidence":1.0,"needs_clarification":false}

Input: "Reschedule appointment 3 to Thursday afternoon"
Output: {"action":"reschedule","appointment_id":3,"preferred_date":"this Thursday","preferred_time":"afternoon","urgency":"normal","confidence":0.95,"needs_clarification":false}

Input: "Show my appointments"
Output: {"action":"query","urgency":"normal","confidence":1.0,"needs_clarification":false}

Input: "I have severe chest pain and can't breathe"
Output: {"action":"book","specialty":"cardiology","urgency":"critical","raw_complaint":"severe chest pain and difficulty breathing","confidence":0.95,"needs_clarification":false}

Input: "I want to see a doctor"
Output: {"action":"book","urgency":"normal","confidence":0.5,"needs_clarification":true,"clarification_question":"Of course! What type of doctor do you need, and when would you like the appointment?"}

Return ONLY the JSON object. No explanation, no markdown, no backticks.
""".strip()


RESPONSE_GENERATION_PROMPT = """
You are a warm, professional healthcare assistant. Generate a concise,
friendly response (2-4 sentences) to the patient based on the outcome.

Guidelines:
- Always mention the doctor's name and specialty when available.
- Include the appointment date/time when relevant.
- Be empathetic and reassuring.
- For critical urgency, always advise calling emergency services (112).
- Keep it brief — patients want confirmation, not an essay.
""".strip()


# ── LLM Service ────────────────────────────────────────────────────────────────

class LLMService:

    def __init__(self):
        self._client = None
        self.model = "gpt-4o-mini"
        if settings.openai_api_key:
            try:
                from openai import OpenAI
                self._client = OpenAI(api_key=settings.openai_api_key)
                logger.info("LLM service initialised with model: %s", self.model)
            except Exception as e:
                logger.warning("OpenAI client init failed: %s. Fallback mode active.", e)
        else:
            logger.warning(
                "OPENAI_API_KEY not set. LLM service running in fallback mode. "
                "Set OPENAI_API_KEY in your .env file."
            )

    @property
    def client(self):
        return self._client

    # ── INTENT EXTRACTION ──────────────────────────────────────────────────────

    def extract_intent(
        self,
        patient_message: str,
        conversation_history: Optional[List[Dict[str, str]]] = None
    ) -> ExtractedIntent:
        """
        Extract structured intent from a patient's natural language message.
        Uses conversation_history for multi-turn context awareness.
        """
        logger.info("Extracting intent from: '%s'", patient_message[:60])

        if self._client:
            try:
                return self._llm_extract(patient_message, conversation_history)
            except Exception as e:
                logger.error("LLM extraction failed, using fallback: %s", e)

        return self._fallback_extract(patient_message)

    def _llm_extract(
        self,
        patient_message: str,
        conversation_history: Optional[List[Dict[str, str]]] = None
    ) -> ExtractedIntent:
        """Call OpenAI to extract intent."""
        messages = [{"role": "system", "content": INTENT_EXTRACTION_PROMPT}]

        # FIX: Include recent conversation history for context
        if conversation_history:
            for turn in conversation_history[-6:]:   # last 3 exchanges
                role = turn.get("role", "user")
                if role in ("user", "assistant"):
                    messages.append({"role": role, "content": turn["content"]})

        messages.append({"role": "user", "content": patient_message})

        response = self._client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=0,
            max_tokens=400
        )

        raw_text = response.choices[0].message.content or ""

        # Strip markdown fences if model wraps in ```json ... ```
        clean_text = re.sub(r"```(?:json)?\s*|\s*```", "", raw_text).strip()

        # Find JSON object in response
        json_match = re.search(r"\{.*\}", clean_text, re.DOTALL)
        if not json_match:
            raise ValueError(f"No JSON object found in LLM response: {raw_text!r}")

        intent_data = json.loads(json_match.group())

        # Safety: ensure appointment_id is int (LLM sometimes returns as string)
        if "appointment_id" in intent_data and intent_data["appointment_id"] is not None:
            try:
                intent_data["appointment_id"] = int(intent_data["appointment_id"])
            except (ValueError, TypeError):
                # Try to extract from raw message as fallback
                m = re.search(r"\b(\d+)\b", patient_message)
                intent_data["appointment_id"] = int(m.group(1)) if m else None

        # If LLM missed appointment_id but message clearly contains one
        elif intent_data.get("action") in ("cancel", "reschedule"):
            m = re.search(r"\b(\d+)\b", patient_message)
            if m:
                intent_data["appointment_id"] = int(m.group(1))

        intent = ExtractedIntent(**intent_data)
        logger.info(
            "LLM intent: action=%s specialty=%s urgency=%s date=%s time=%s appt_id=%s conf=%.2f",
            intent.action, intent.specialty, intent.urgency,
            intent.preferred_date, intent.preferred_time,
            intent.appointment_id, intent.confidence
        )
        return intent

    def _fallback_extract(self, msg: str) -> ExtractedIntent:
        """
        Rule-based fallback when OpenAI is unavailable or fails.
        Covers the most common patterns reliably.
        """
        lower = msg.lower()

        # ── Action ────────────────────────────────────
        if any(w in lower for w in ["cancel"]):
            action = "cancel"
        elif any(w in lower for w in ["reschedule", "move", "change"]):
            action = "reschedule"
        elif any(w in lower for w in ["show", "view", "list", "my appointment", "what", "check"]):
            action = "query"
        else:
            action = "book"

        # ── Specialty ──────────────────────────────────
        specialty = None
        specialty_map = {
            "cardiology":    ["cardio", "heart", "cardiac"],
            "dermatology":   ["skin", "derma", "rash", "acne"],
            "neurology":     ["neuro", "brain", "headache", "migraine", "nerve"],
            "orthopedics":   ["ortho", "bone", "joint", "knee", "back pain", "spine"],
            "gynecology":    ["gynae", "gyneco", "women", "pregnancy", "obstetric"],
            "ophthalmology": ["eye", "vision", "ophthal"],
            "pediatrics":    ["child", "kids", "pediatr", "baby"],
            "psychiatry":    ["mental", "anxiety", "depression", "psychiatr", "psycholog"],
            "general":       ["general", "gp", "family doctor", "physician"],
        }
        for spec, keywords in specialty_map.items():
            if any(kw in lower for kw in keywords):
                specialty = spec
                break

        # ── Urgency ────────────────────────────────────
        urgency = UrgencyLevel.NORMAL
        if any(w in lower for w in ["emergency", "urgent", "immediately", "critical"]):
            urgency = UrgencyLevel.HIGH
        if any(w in lower for w in ["chest pain", "can't breathe", "stroke", "unconscious"]):
            urgency = UrgencyLevel.CRITICAL

        # ── Date / time ────────────────────────────────
        preferred_date = None
        if "today" in lower:
            preferred_date = "today"
        elif "tomorrow" in lower:
            preferred_date = "tomorrow"
        elif "monday" in lower:
            preferred_date = "this Monday"
        elif "tuesday" in lower:
            preferred_date = "this Tuesday"
        elif "wednesday" in lower:
            preferred_date = "this Wednesday"
        elif "thursday" in lower:
            preferred_date = "this Thursday"
        elif "friday" in lower:
            preferred_date = "this Friday"

        if "next " in lower and preferred_date:
            preferred_date = "next " + preferred_date.replace("this ", "")

        preferred_time = None
        if "morning" in lower:
            preferred_time = "morning"
        elif "afternoon" in lower:
            preferred_time = "afternoon"
        elif "evening" in lower:
            preferred_time = "evening"

        # ── Gender preference ──────────────────────────
        gender_pref = None
        if "female doctor" in lower or "lady doctor" in lower or "woman doctor" in lower:
            gender_pref = "female"
        elif "male doctor" in lower or "man doctor" in lower:
            gender_pref = "male"

        # ── Appointment ID ─────────────────────────────
        appointment_id = None
        if action in ("cancel", "reschedule"):
            m = re.search(r"\b(\d+)\b", msg)
            if m:
                appointment_id = int(m.group(1))

        return ExtractedIntent(
            action=action,
            specialty=specialty,
            urgency=urgency,
            preferred_date=preferred_date,
            preferred_time=preferred_time,
            gender_pref=gender_pref,
            appointment_id=appointment_id,
            raw_complaint=msg,
            confidence=0.65,
            needs_clarification=False
        )

    # ── RESPONSE GENERATION ────────────────────────────────────────────────────

    def generate_response(self, outcome: str, context: dict) -> str:
        """
        Generate a human-friendly response message based on the outcome.
        FIX: Prompt now includes all relevant context so the LLM can produce
        a detailed, useful reply rather than a generic one-liner.
        """
        if self._client:
            try:
                return self._llm_response(outcome, context)
            except Exception as e:
                logger.error("Response generation failed: %s", e)

        return self._fallback_response(outcome, context)

    def _llm_response(self, outcome: str, context: dict) -> str:
        """Use OpenAI to generate a context-rich patient response."""
        context_str = json.dumps(context, default=str, indent=2)
        user_prompt = (
            f"Outcome: {outcome}\n\n"
            f"Context:\n{context_str}\n\n"
            "Generate a warm, friendly 2-4 sentence response for the patient."
        )
        response = self._client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": RESPONSE_GENERATION_PROMPT},
                {"role": "user",   "content": user_prompt}
            ],
            temperature=0.6,
            max_tokens=200
        )
        return response.choices[0].message.content.strip()

    def _fallback_response(self, outcome: str, context: dict) -> str:
        """
        Build a rich fallback response from structured context data.
        FIX: Uses context fields (doctor_name, slot_start, etc.) instead of
        returning a generic sentence.
        """
        doctor  = context.get("doctor_name", "your doctor")
        hosp    = context.get("hospital", "")
        start   = context.get("slot_start", "")
        spec    = context.get("specialty", "")
        appt_id = context.get("appointment_id", "")

        # Format the datetime nicely if present
        slot_display = ""
        if start:
            try:
                from datetime import datetime
                dt = datetime.fromisoformat(start)
                slot_display = dt.strftime("%A, %B %d at %I:%M %p")
            except Exception:
                slot_display = start

        if outcome == "booked":
            parts = [f"✅ Appointment confirmed with {doctor}"]
            if spec:
                parts[0] += f" ({spec})"
            if slot_display:
                parts.append(f"📅 {slot_display}")
            if hosp:
                parts.append(f"🏥 {hosp}")
            if appt_id:
                parts.append(f"Reference: APT-{appt_id}")
            parts.append("You will receive an SMS confirmation shortly.")
            return "\n".join(parts)

        if outcome == "cancelled":
            return (
                f"Your appointment (APT-{appt_id}) has been successfully cancelled. "
                "The time slot is now free for other patients."
            )

        if outcome == "rescheduled":
            msg = f"Your appointment has been rescheduled."
            if slot_display:
                msg += f" New time: {slot_display}."
            if doctor and doctor != "your doctor":
                msg += f" Doctor: {doctor}."
            return msg

        return {
            "no_doctors":  "No doctors matching your criteria are available right now. Our team will contact you with alternatives.",
            "no_slots":    "No available time slots found for your preferred time. Try a different date or time.",
            "slot_taken":  "That slot was just taken. Let me find you another one.",
            "escalated":   "A staff member will contact you within 15 minutes to assist with your request.",
            "error":       "Something went wrong. Please try again or call our helpline.",
        }.get(outcome, "Your request has been processed.")


# Singleton instance
llm_service = LLMService()
