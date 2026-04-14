"""
app/agent/controller.py

Agent controller — the PLAN → ACT → OBSERVE loop.

FIXES applied:
  1. _plan() now passes conversation_history to the LLM for multi-turn awareness.
  2. _act_book() uses scheduler.get_best_available_doctor_and_slot() instead of
     the old two-step approach that always returned the same doctor.
  3. AgentResponse now includes appointment_details for rich frontend rendering.
  4. generate_response() was called as self.llm.generate_response — now correct.
  5. handle_message() accepts conversation_history from the request.
"""

import uuid
import json
from sqlalchemy.orm import Session

from app.agent.llm      import llm_service
from app.agent.schemas  import (
    PatientMessage, AgentResponse,
    ExtractedIntent, AgentObservation, UrgencyLevel
)
from app.db.models      import AuditLog, AgentAction, Appointment, AppointmentStatus
from app.utils.config   import settings
from app.utils.logger   import get_logger
from app.utils.tracer   import RequestTracer

logger = get_logger(__name__)


def check_safety_rules(intent: ExtractedIntent, attempt: int) -> tuple:
    if intent.urgency == UrgencyLevel.CRITICAL:
        return True, "critical_urgency"
    if attempt > settings.max_agent_retries:
        return True, "max_retries_exceeded"
    return False, ""


class AgentController:

    def __init__(self, db: Session):
        self.db = db
        from app.services.scheduler import SchedulerService
        from app.services.booking   import BookingService
        self.scheduler = SchedulerService(db)
        self.booking   = BookingService(db)

    def handle_message(self, request: PatientMessage) -> AgentResponse:
        session_id = request.session_id or f"sess_{uuid.uuid4().hex[:12]}"
        # FIX: Get conversation history from request
        conversation_history = request.conversation_history or []

        tracer  = RequestTracer(session_id, request.patient_id, request.message)
        attempt = 1

        while attempt <= settings.max_agent_retries + 1:
            try:
                # ── PLAN ───────────────────────────────────────────────────
                tracer.step("PLAN", "Calling LLM for intent extraction...")
                intent = self._plan(
                    request.message, session_id, attempt, conversation_history
                )

                if intent.needs_clarification:
                    tracer.done("clarification_needed")
                    return AgentResponse(
                        session_id      = session_id,
                        message         = intent.clarification_question or
                                          "Could you please provide more details?",
                        status          = "clarification_needed",
                        requires_action = True
                    )

                tracer.step(
                    "PLAN",
                    f"Intent: {intent.action} | {intent.specialty} | "
                    f"{intent.urgency} | conf={intent.confidence:.2f}"
                )

                # ── SAFETY ─────────────────────────────────────────────────
                should_escalate, reason = check_safety_rules(intent, attempt)
                if should_escalate:
                    tracer.step("SAFETY", f"ESCALATING: {reason}", success=False)
                    tracer.done("escalated")
                    return self._escalate(session_id, request.patient_id,
                                          intent, reason)

                tracer.step("SAFETY", "No safety rules triggered")

                # ── ACT ────────────────────────────────────────────────────
                tracer.step("ACT", f"Executing: {intent.action}")
                action_result = self._act(intent, request.patient_id,
                                          session_id, tracer)

                # ── OBSERVE ────────────────────────────────────────────────
                observation = self._observe(action_result, intent, attempt,
                                            session_id, request.patient_id)

                tracer.step(
                    "OBSERVE",
                    f"Outcome: {observation.outcome}",
                    success=observation.success
                )

                # ── SUCCESS ────────────────────────────────────────────────
                if observation.success:
                    appt_id      = (observation.data or {}).get("appointment_id")
                    appt_details = self._build_appointment_details(observation.data or {})

                    if observation.outcome == "query_completed":
                        patient_msg = (observation.data or {}).get(
                            "message", "Here are your appointments."
                        )
                    elif observation.outcome == "clarification_needed":
                        patient_msg = (observation.data or {}).get("message", "")
                    else:
                        # FIX: correct attribute access — was self.llm.generate_response
                        patient_msg = llm_service.generate_response(
                            outcome=observation.outcome,
                            context=observation.data or {}
                        )

                    tracer.done("completed", appointment_id=appt_id)
                    return AgentResponse(
                        session_id          = session_id,
                        message             = patient_msg,
                        status              = "completed",
                        appointment_id      = appt_id,
                        requires_action     = False,
                        appointment_details = appt_details  # FIX: structured data
                    )

                # ── ADAPT ──────────────────────────────────────────────────
                tracer.step(
                    "ADAPT",
                    f"Attempt {attempt} failed ({observation.outcome}), retrying..."
                )
                attempt += 1
                continue

            except Exception as e:
                tracer.step("ERROR", str(e)[:80], success=False)
                logger.error("Agent loop error attempt %d: %s", attempt, e,
                             exc_info=True)
                attempt += 1
                continue

        tracer.done("escalated")
        return self._escalate(
            session_id, request.patient_id,
            ExtractedIntent(action="book", urgency=UrgencyLevel.NORMAL, confidence=0),
            "max_retries_exceeded"
        )

    # ── Plan ───────────────────────────────────────────────────────────────────

    def _plan(
        self,
        message: str,
        session_id: str,
        attempt: int,
        conversation_history: list
    ) -> ExtractedIntent:
        # FIX: pass conversation_history for multi-turn context
        intent = llm_service.extract_intent(
            patient_message=message,
            conversation_history=conversation_history
        )
        self._log(
            session_id, None, AgentAction.PLAN,
            f"Intent: {intent.action} | {intent.specialty} | {intent.urgency}",
            input_data=message,
            output_data=intent.model_dump_json(),
            success=True
        )
        return intent

    # ── Act ────────────────────────────────────────────────────────────────────

    def _act(self, intent: ExtractedIntent, patient_id: int,
             session_id: str, tracer: RequestTracer) -> dict:
        self._log(session_id, patient_id, AgentAction.ACT,
                  f"Action: {intent.action}")

        dispatch = {
            "book":       lambda: self._act_book(intent, patient_id, tracer),
            "cancel":     lambda: self._act_cancel(intent, patient_id),
            "reschedule": lambda: self._act_reschedule(intent, patient_id),
            "query":      lambda: self._act_query(intent, patient_id),
        }
        handler = dispatch.get(intent.action)
        if handler:
            return handler()
        return {"status": "error", "error": f"Unknown action: {intent.action}"}

    def _act_book(self, intent: ExtractedIntent, patient_id: int,
                  tracer: RequestTracer) -> dict:
        """
        FIX for same-doctor-always bug:
        Use scheduler.get_best_available_doctor_and_slot() which picks the
        best (doctor, slot) pair across ALL matching doctors simultaneously.
        """
        tracer.step(
            "ACT",
            f"Finding best doctor+slot for specialty={intent.specialty}, "
            f"city={intent.location}, date={intent.preferred_date}"
        )

        doctor, slot = self.scheduler.get_best_available_doctor_and_slot(
            specialty      = intent.specialty,
            city           = intent.location,
            gender         = intent.gender_pref,
            preferred_date = intent.preferred_date,
            preferred_time = intent.preferred_time
        )

        if not doctor:
            tracer.step("ACT", "No matching doctors found", success=False)
            return {"status": "no_doctors", "error": "No matching doctors found"}

        if not slot:
            tracer.step("ACT", "No available slots found", success=False)
            return {"status": "no_slots", "error": "No available slots"}

        tracer.step(
            "ACT",
            f"Booking with {doctor.full_name} at "
            f"{slot.start_time.strftime('%a %d %b %H:%M')}"
        )

        return self.booking.book_appointment(
            patient_id = patient_id,
            doctor_id  = doctor.id,
            slot_id    = slot.id,
            complaint  = intent.raw_complaint,
            urgency    = intent.urgency.value
        )

    def _act_cancel(self, intent: ExtractedIntent, patient_id: int) -> dict:
        if not intent.appointment_id:
            return {
                "status": "clarification",
                "outcome": "clarification_needed",
                "message": "Please provide the appointment ID to cancel. "
                           "You can say 'Cancel appointment 5' for example."
            }
        return self.booking.cancel_appointment(
            appointment_id = intent.appointment_id,
            patient_id     = patient_id
        )

    def _act_reschedule(self, intent: ExtractedIntent, patient_id: int) -> dict:
        if not intent.appointment_id:
            return {
                "status": "clarification",
                "outcome": "clarification_needed",
                "message": "Please provide the appointment ID to reschedule. "
                           "Example: 'Reschedule appointment 5 to Thursday afternoon'"
            }

        if not intent.preferred_date or not intent.preferred_time:
            return {
                "status": "clarification",
                "outcome": "clarification_needed",
                "message": "What date and time would you like to reschedule to? "
                           "For example: 'Thursday afternoon' or 'next Monday morning'."
            }

        existing = self.db.query(Appointment).filter(
            Appointment.id == intent.appointment_id
        ).first()

        if not existing:
            return {"status": "error", "error": "Appointment not found."}

        new_slots = self.scheduler.find_available_slots(
            doctor_ids     = [existing.doctor_id],
            preferred_date = intent.preferred_date,
            preferred_time = intent.preferred_time
        )

        if not new_slots:
            return {"status": "no_slots", "error": "No available slots for rescheduling."}

        return self.booking.reschedule_appointment(
            appointment_id = intent.appointment_id,
            new_slot_id    = new_slots[0].id,
            patient_id     = patient_id
        )

    def _act_query(self, intent: ExtractedIntent, patient_id: int) -> dict:
        """
        FIX: Query now returns doctor name and formatted time, not just IDs.
        """
        from app.db.models import Doctor, TimeSlot
        appointments = (
            self.db.query(Appointment)
            .filter(
                Appointment.patient_id == patient_id,
                Appointment.status != AppointmentStatus.CANCELLED
            )
            .order_by(Appointment.created_at.desc())
            .all()
        )

        if not appointments:
            return {
                "status":  "success",
                "outcome": "query_completed",
                "message": "You have no upcoming appointments. "
                           "Would you like to book one?"
            }

        lines = ["**Your appointments:**\n"]
        for a in appointments:
            doctor = self.db.query(Doctor).filter(Doctor.id == a.doctor_id).first()
            slot   = self.db.query(TimeSlot).filter(TimeSlot.id == a.slot_id).first()

            doctor_name = doctor.full_name if doctor else "Unknown Doctor"
            specialty   = doctor.specialty  if doctor else ""
            hospital    = doctor.hospital_name if doctor else ""

            slot_str = ""
            if slot:
                try:
                    slot_str = slot.start_time.strftime("%a, %d %b at %I:%M %p")
                except Exception:
                    slot_str = str(slot.start_time)

            lines.append(
                f"• APT-{a.id} | {doctor_name}"
                + (f" ({specialty})" if specialty else "")
                + (f" | {slot_str}" if slot_str else "")
                + (f" | {hospital}" if hospital else "")
                + f" | Status: {a.status.value.upper()}"
            )

        return {
            "status":  "success",
            "outcome": "query_completed",
            "message": "\n".join(lines)
        }

    # ── Observe ────────────────────────────────────────────────────────────────

    def _observe(self, action_result: dict, intent: ExtractedIntent,
                 attempt: int, session_id: str, patient_id: int) -> AgentObservation:

        if action_result.get("status") == "clarification":
            return AgentObservation(
                outcome="clarification_needed",
                next_action="ask_user",
                success=True,
                data=action_result,
                attempt_number=attempt
            )

        status = action_result.get("status", "error")

        if status == "success":
            self._log(session_id, patient_id, AgentAction.OBSERVE,
                      "Action succeeded", success=True,
                      output_data=json.dumps(action_result, default=str))
            return AgentObservation(
                outcome        = action_result.get("outcome", "completed"),
                next_action    = "notify_patient",
                success        = True,
                data           = action_result,
                attempt_number = attempt
            )

        failure_map = {
            "no_doctors": ("no_doctors",  "replan_specialty"),
            "no_slots":   ("no_slots",    "replan_slot"),
            "slot_taken": ("slot_taken",  "replan_slot"),
            "error":      ("error",       "retry_or_escalate"),
        }
        outcome, next_action = failure_map.get(status, ("unknown_error", "escalate"))

        self._log(session_id, patient_id, AgentAction.OBSERVE,
                  f"Action failed: {outcome}", success=False,
                  output_data=json.dumps(action_result, default=str))

        return AgentObservation(
            outcome        = outcome,
            next_action    = next_action,
            success        = False,
            error_message  = action_result.get("error"),
            attempt_number = attempt
        )

    # ── Escalate ───────────────────────────────────────────────────────────────

    def _escalate(self, session_id: str, patient_id: int,
                  intent: ExtractedIntent, reason: str) -> AgentResponse:
        logger.warning("ESCALATING session=%s reason=%s", session_id, reason)
        self._log(session_id, patient_id, AgentAction.ESCALATE,
                  f"Escalated: {reason}", success=True,
                  input_data=intent.model_dump_json())

        messages = {
            "critical_urgency":
                "⚠️ This sounds like a medical emergency! "
                "Please call emergency services (112) immediately. "
                "A healthcare coordinator has also been alerted.",
            "max_retries_exceeded":
                "I wasn't able to complete your booking automatically. "
                "A staff member will contact you within 15 minutes.",
            "no_doctors":
                "No specialists matching your requirements are available right now. "
                "Our team will contact you with alternatives shortly.",
        }
        return AgentResponse(
            session_id      = session_id,
            message         = messages.get(reason,
                              "A staff member will assist you shortly."),
            status          = "escalated",
            requires_action = False
        )

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _build_appointment_details(self, data: dict) -> dict | None:
        """
        FIX: Extract structured fields from action_result for frontend card rendering.
        """
        if not data:
            return None
        keys = ["appointment_id", "doctor_name", "specialty", "hospital",
                "slot_start", "slot_end", "patient_name"]
        details = {k: data[k] for k in keys if k in data}
        return details if details else None

    def _log(self, session_id, patient_id, action, description,
             input_data=None, output_data=None, success=None,
             error_message=None):
        try:
            log = AuditLog(
                session_id    = session_id,
                patient_id    = patient_id,
                action        = action,
                description   = description,
                input_data    = str(input_data)  if input_data  else None,
                output_data   = str(output_data) if output_data else None,
                success       = success,
                error_message = error_message
            )
            self.db.add(log)
            self.db.commit()
        except Exception as e:
            logger.error("Audit log failed: %s", e)
