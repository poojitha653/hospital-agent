"""
app/utils/tracer.py

Request tracer — prints a clear, visual timeline of every
agent decision to your terminal.

Instead of scattered log lines, you see:

  ┌─────────────────────────────────────────────────────┐
  │  REQUEST  sess_abc123  patient=1                    │
  │  "I need a cardiologist this Thursday morning"      │
  └─────────────────────────────────────────────────────┘
     0ms  [PLAN]    Intent: book | cardiology | normal | conf=0.95
    12ms  [SAFETY]  No safety rules triggered
    14ms  [ACT]     Tool: search_doctors(specialty=cardiology, city=Hyderabad)
   142ms  [OBSERVE] Found 2 doctors
   145ms  [ACT]     Tool: find_available_slots(doctor_ids=[1,3], date=Thursday)
   389ms  [OBSERVE] Found 8 slots
   391ms  [ACT]     Tool: book_appointment(patient=1, doctor=1, slot=42)
   451ms  [OBSERVE] SUCCESS — appointment_id=7
   452ms  [NOTIFY]  Confirmation queued (background thread)
   453ms  [DONE]    Total: 453ms
"""

import time
from typing import Optional
from app.utils.logger import get_logger

logger = get_logger(__name__)


class RequestTracer:
    """
    Tracks the timeline of a single agent request.
    Create one per request, call .step() at each phase.
    """

    def __init__(self, session_id: str, patient_id: int, message: str):
        self.session_id = session_id
        self.patient_id = patient_id
        self.message    = message
        self.start_time = time.time()
        self.steps      = []

        self._print_header()

    def step(self, phase: str, detail: str, success: bool = True):
        """Records and prints one step in the request timeline."""
        elapsed_ms = int((time.time() - self.start_time) * 1000)
        status     = "OK " if success else "ERR"

        self.steps.append({
            "phase":      phase,
            "detail":     detail,
            "elapsed_ms": elapsed_ms,
            "success":    success
        })

        # Print with aligned columns
        logger.info("  %5dms  [%-8s] %s  %s",
                    elapsed_ms, phase, status, detail)

    def done(self, outcome: str, appointment_id: Optional[int] = None):
        """Prints the final summary line."""
        total_ms = int((time.time() - self.start_time) * 1000)

        appt_str = f"  appointment_id={appointment_id}" if appointment_id else ""
        logger.info("  %5dms  [DONE    ] OK  %s%s",
                    total_ms, outcome.upper(), appt_str)
        self._print_footer(total_ms, outcome)

    def error(self, message: str):
        """Prints an error and closes the trace."""
        total_ms = int((time.time() - self.start_time) * 1000)
        logger.error("  %5dms  [ERROR   ] ERR %s", total_ms, message)
        self._print_footer(total_ms, "ERROR")

    def _print_header(self):
        border = "─" * 60
        logger.info("")
        logger.info("┌%s┐", border)
        logger.info("│  REQUEST  session=%-20s patient=%-6d     │",
                    self.session_id[:20], self.patient_id)
        logger.info("│  \"%s\"%-*s│",
                    self.message[:48],
                    max(0, 48 - len(self.message[:48])), "")
        logger.info("└%s┘", border)

    def _print_footer(self, total_ms: int, outcome: str):
        logger.info("  Total: %dms | Steps: %d | Outcome: %s",
                    total_ms, len(self.steps), outcome)
        logger.info("")
