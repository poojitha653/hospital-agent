"""
app/agent/schemas.py

Pydantic schemas define the shape of data flowing through the system.
FastAPI uses these to validate requests, serialize responses, and
auto-generate API docs.
"""

from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from datetime import datetime
from enum import Enum


# ── Enums ─────────────────────────────────────────────────────────────────────

class UrgencyLevel(str, Enum):
    LOW      = "low"
    NORMAL   = "normal"
    HIGH     = "high"
    CRITICAL = "critical"

class AppointmentStatus(str, Enum):
    PENDING     = "pending"
    CONFIRMED   = "confirmed"
    CANCELLED   = "cancelled"
    RESCHEDULED = "rescheduled"
    COMPLETED   = "completed"
    ESCALATED   = "escalated"


# ── Request schemas ────────────────────────────────────────────────────────────

class PatientMessage(BaseModel):
    """
    What the patient sends when chatting with the agent.
    conversation_history allows multi-turn context for the LLM.
    """
    patient_id: int
    message: str = Field(..., min_length=1, max_length=2000)
    session_id: Optional[str] = None
    # FIX: Added conversation_history so LLM has multi-turn context
    conversation_history: Optional[List[Dict[str, str]]] = Field(
        default_factory=list,
        description="Previous turns: [{role: user|assistant, content: str}]"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "patient_id": 1,
                "message": "I need to see a cardiologist this Thursday morning",
                "session_id": None,
                "conversation_history": []
            }
        }

class PatientCreate(BaseModel):
    """Used when registering a new patient."""
    full_name:  str = Field(..., min_length=2, max_length=100)
    phone:      str = Field(..., min_length=10, max_length=20)
    email:      Optional[str] = None
    age:        Optional[int] = Field(None, ge=0, le=120)
    gender:     Optional[str] = None
    medical_history: Optional[str] = None

class AppointmentReschedule(BaseModel):
    """Used when rescheduling an existing appointment."""
    appointment_id: int
    new_slot_id:    int
    reason:         Optional[str] = None


# ── Internal agent schemas ─────────────────────────────────────────────────────

class ExtractedIntent(BaseModel):
    """
    What the LLM extracts from a patient's natural language message.
    Output of the Plan phase.
    """
    action:          str           # "book" | "cancel" | "reschedule" | "query"
    specialty:       Optional[str] = None
    urgency:         UrgencyLevel  = UrgencyLevel.NORMAL
    preferred_date:  Optional[str] = None
    preferred_time:  Optional[str] = None
    location:        Optional[str] = None
    gender_pref:     Optional[str] = None
    language_pref:   Optional[str] = None
    appointment_id:  Optional[int] = None
    raw_complaint:   Optional[str] = None
    confidence:      float         = 1.0
    needs_clarification: bool      = False
    clarification_question: Optional[str] = None

class DoctorInfo(BaseModel):
    """Doctor details for agent decision-making."""
    id:               int
    full_name:        str
    specialty:        str
    hospital_name:    str
    city:             str
    rating:           float
    experience_years: Optional[int]
    consultation_fee: Optional[float]
    languages_spoken: str

class SlotInfo(BaseModel):
    """A single available time slot."""
    id:         int
    doctor_id:  int
    start_time: datetime
    end_time:   datetime
    status:     str

class AgentObservation(BaseModel):
    """
    Structured result of the Observe phase.
    Tells the controller what happened and what to do next.
    """
    outcome:        str
    next_action:    str
    success:        bool
    data:           Optional[dict] = None
    error_message:  Optional[str]  = None
    attempt_number: int            = 1


# ── Response schemas ───────────────────────────────────────────────────────────

class AgentResponse(BaseModel):
    """
    What the API returns to the patient after processing their message.
    FIX: Added structured appointment_details so frontend can render a rich card
    without parsing free-text.
    """
    session_id:          str
    message:             str
    status:              str
    appointment_id:      Optional[int]  = None
    requires_action:     bool           = False
    # FIX: Structured data so frontend doesn't have to parse text
    appointment_details: Optional[Dict[str, Any]] = None

    class Config:
        json_schema_extra = {
            "example": {
                "session_id": "sess_abc123",
                "message": "I've booked you with Dr. Priya Sharma (Cardiology) on Thursday at 9:00 AM.",
                "status": "completed",
                "appointment_id": 42,
                "requires_action": False,
                "appointment_details": {
                    "doctor_name": "Dr. Priya Sharma",
                    "specialty": "Cardiology",
                    "hospital": "Apollo Hospitals",
                    "slot_start": "2026-04-17T09:00:00",
                    "slot_end": "2026-04-17T09:30:00"
                }
            }
        }

class PatientResponse(BaseModel):
    """Patient details returned by the API."""
    id:        int
    full_name: str
    phone:     str
    email:     Optional[str]

    class Config:
        from_attributes = True

class AppointmentResponse(BaseModel):
    """Appointment details returned by the API."""
    id:                int
    status:            str
    urgency:           str
    patient_complaint: Optional[str]
    created_at:        datetime

    class Config:
        from_attributes = True
