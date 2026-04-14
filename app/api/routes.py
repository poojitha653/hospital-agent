"""
app/api/routes.py

All HTTP endpoints for the healthcare agent system.

FIXES applied:
  1. /chat now passes conversation_history to controller.
  2. Added GET /patients/{patient_id}/validate endpoint for frontend to verify
     patient before starting chat.
  3. Appointment list returns richer data (doctor name, slot time).
  4. Added GET /doctors/{doctor_id} endpoint.
  5. All routes return consistent JSON error shapes.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models   import Patient, Doctor, Appointment, TimeSlot, SlotStatus
from app.agent.controller import AgentController
from app.agent.schemas    import (
    PatientMessage, AgentResponse,
    PatientCreate, PatientResponse,
    AppointmentReschedule
)
from app.utils.logger import get_logger

logger = get_logger(__name__)

router = APIRouter()


# ── Health check ──────────────────────────────────────────────────────────────

@router.get("/health")
def health_check():
    """Health check — used by load balancers and monitoring."""
    return {"status": "ok", "service": "healthcare-agent"}


# ── Patient endpoints ─────────────────────────────────────────────────────────

@router.post("/patients", response_model=PatientResponse, status_code=201)
def register_patient(patient_data: PatientCreate, db: Session = Depends(get_db)):
    """Register a new patient."""
    existing = db.query(Patient).filter(Patient.phone == patient_data.phone).first()
    if existing:
        raise HTTPException(status_code=409,
                            detail="A patient with this phone number already exists")

    patient = Patient(**patient_data.model_dump())
    db.add(patient)
    db.commit()
    db.refresh(patient)

    logger.info("New patient registered: id=%d name=%s", patient.id, patient.full_name)
    return patient


@router.get("/patients/{patient_id}", response_model=PatientResponse)
def get_patient(patient_id: int, db: Session = Depends(get_db)):
    """Get patient details by ID."""
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    return patient


@router.get("/patients/{patient_id}/validate")
def validate_patient(patient_id: int, db: Session = Depends(get_db)):
    """
    FIX: Frontend calls this before opening chat to confirm the patient exists.
    Returns minimal info so the UI can greet the patient by name.
    """
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    return {
        "valid":     True,
        "id":        patient.id,
        "full_name": patient.full_name
    }


# ── Main agent chat endpoint ──────────────────────────────────────────────────

@router.post("/chat", response_model=AgentResponse)
def chat(request: PatientMessage, db: Session = Depends(get_db)):
    """
    THE MAIN ENDPOINT.
    Patient sends a message → agent processes it → returns response.

    Handles: booking, cancellation, rescheduling, queries.
    conversation_history enables multi-turn LLM context.
    """
    patient = db.query(Patient).filter(Patient.id == request.patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")

    logger.info("Chat request: patient=%d message='%s'",
                request.patient_id, request.message[:60])

    controller = AgentController(db=db)
    response   = controller.handle_message(request)
    return response


# ── Appointment endpoints ─────────────────────────────────────────────────────

@router.get("/appointments/{patient_id}")
def get_patient_appointments(patient_id: int, db: Session = Depends(get_db)):
    """Get all appointments for a patient with joined doctor and slot data."""
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")

    appointments = db.query(Appointment).filter(
        Appointment.patient_id == patient_id
    ).order_by(Appointment.created_at.desc()).all()

    results = []
    for appt in appointments:
        doctor = db.query(Doctor).filter(Doctor.id == appt.doctor_id).first()
        slot   = db.query(TimeSlot).filter(TimeSlot.id == appt.slot_id).first()

        slot_start = None
        slot_end   = None
        if slot:
            try:
                slot_start = slot.start_time.isoformat()
                slot_end   = slot.end_time.isoformat()
            except Exception:
                pass

        results.append({
            "id":          appt.id,
            "status":      appt.status.value,
            "urgency":     appt.urgency.value,
            "doctor_name": doctor.full_name    if doctor else "Unknown",
            "specialty":   doctor.specialty    if doctor else "Unknown",
            "hospital":    doctor.hospital_name if doctor else "Unknown",
            "city":        doctor.city          if doctor else "",
            "slot_start":  slot_start,
            "slot_end":    slot_end,
            "complaint":   appt.patient_complaint,
            "created_at":  appt.created_at.isoformat()
        })

    return {"patient_id": patient_id, "appointments": results}


# ── Doctor endpoints ──────────────────────────────────────────────────────────

@router.get("/doctors")
def list_doctors(
    specialty: str  = None,
    city:      str  = None,
    db: Session     = Depends(get_db)
):
    """List available doctors with optional specialty/city filters."""
    query = db.query(Doctor).filter(Doctor.is_active == True)

    if specialty:
        query = query.filter(Doctor.specialty.ilike(f"%{specialty}%"))
    if city:
        query = query.filter(Doctor.city.ilike(f"%{city}%"))

    doctors = query.order_by(Doctor.rating.desc()).all()

    return {
        "count": len(doctors),
        "doctors": [
            {
                "id":          d.id,
                "name":        d.full_name,
                "specialty":   d.specialty,
                "hospital":    d.hospital_name,
                "city":        d.city,
                "rating":      d.rating,
                "experience":  d.experience_years,
                "fee":         d.consultation_fee,
                "gender":      d.gender,
                "languages":   d.languages_spoken,
            }
            for d in doctors
        ]
    }


@router.get("/doctors/{doctor_id}")
def get_doctor(doctor_id: int, db: Session = Depends(get_db)):
    """Get details for a specific doctor."""
    doctor = db.query(Doctor).filter(Doctor.id == doctor_id).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return {
        "id":          doctor.id,
        "name":        doctor.full_name,
        "specialty":   doctor.specialty,
        "hospital":    doctor.hospital_name,
        "city":        doctor.city,
        "rating":      doctor.rating,
        "experience":  doctor.experience_years,
        "fee":         doctor.consultation_fee,
        "gender":      doctor.gender,
        "languages":   doctor.languages_spoken,
        "is_active":   doctor.is_active,
    }


# ── Admin / audit endpoints ───────────────────────────────────────────────────

@router.get("/admin/audit/{session_id}")
def get_audit_trail(session_id: str, db: Session = Depends(get_db)):
    """Returns the full agent reasoning trail for a session."""
    from app.db.models import AuditLog
    logs = db.query(AuditLog).filter(
        AuditLog.session_id == session_id
    ).order_by(AuditLog.timestamp).all()

    return {
        "session_id": session_id,
        "log_count":  len(logs),
        "trail": [
            {
                "timestamp":   log.timestamp.isoformat(),
                "action":      log.action.value,
                "description": log.description,
                "success":     log.success
            }
            for log in logs
        ]
    }


# ── Root redirect ─────────────────────────────────────────────────────────────

@router.get("/", include_in_schema=False)
def serve_frontend():
    """Redirect root to chat UI."""
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/chat-ui")
