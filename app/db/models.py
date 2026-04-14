"""
app/db/models.py

This file defines ALL database tables as Python classes.
Each class = one table. Each attribute = one column.

Relationships between tables:
  Patient     ──< Appointment >──  Doctor
  Doctor      ──< TimeSlot
  Appointment ──  TimeSlot (one slot is used by one appointment)
  AuditLog    records everything the agent does
"""

from sqlalchemy import (
    Column, Integer, String, Boolean, DateTime, 
    Text, ForeignKey, Enum, Float
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from datetime import datetime
import enum

from app.db.database import Base


# ── Enums ─────────────────────────────────────────────────────────────────────
# Enums restrict a column to a fixed set of values.
# This prevents invalid data like status="boook3d" from entering the DB.

class AppointmentStatus(str, enum.Enum):
    PENDING    = "pending"      # agent is working on it
    CONFIRMED  = "confirmed"    # successfully booked
    CANCELLED  = "cancelled"    # cancelled by patient or doctor
    RESCHEDULED = "rescheduled" # moved to new time
    COMPLETED  = "completed"    # appointment happened
    ESCALATED  = "escalated"    # handed to human operator

class UrgencyLevel(str, enum.Enum):
    LOW      = "low"            # routine checkup
    NORMAL   = "normal"         # standard appointment
    HIGH     = "high"           # needs attention soon
    CRITICAL = "critical"       # emergency — always escalates to human

class SlotStatus(str, enum.Enum):
    AVAILABLE = "available"
    LOCKED    = "locked"        # being booked right now (race condition prevention)
    BOOKED    = "booked"
    BLOCKED   = "blocked"       # doctor marked unavailable

class AgentAction(str, enum.Enum):
    PLAN       = "plan"
    ACT        = "act"
    OBSERVE    = "observe"
    ADAPT      = "adapt"
    ESCALATE   = "escalate"


# ── Patient model ─────────────────────────────────────────────────────────────

class Patient(Base):
    __tablename__ = "patients"

    # Primary key — unique ID for every patient
    id            = Column(Integer, primary_key=True, index=True)

    # Personal info
    full_name     = Column(String(100), nullable=False)
    phone         = Column(String(20),  nullable=False, unique=True)
    email         = Column(String(100), nullable=True)
    age           = Column(Integer,     nullable=True)
    gender        = Column(String(10),  nullable=True)

    # Medical info — stored as text, never sent to LLM
    medical_history = Column(Text, nullable=True)
    allergies       = Column(Text, nullable=True)

    # Flags
    is_minor          = Column(Boolean, default=False)    # requires guardian
    priority_flag     = Column(Boolean, default=False)    # VIP / chronic patient
    preferred_language = Column(String(20), default="english")
    preferred_gender_doctor = Column(String(10), nullable=True)

    # Timestamps — func.now() auto-sets to current time in DB
    created_at    = Column(DateTime, default=func.now())
    updated_at    = Column(DateTime, default=func.now(), onupdate=func.now())

    # Relationship — one patient can have many appointments
    # back_populates creates a two-way link: patient.appointments and appointment.patient
    appointments  = relationship("Appointment", back_populates="patient")

    def __repr__(self):
        return f"<Patient id={self.id} name={self.full_name}>"


# ── Doctor model ──────────────────────────────────────────────────────────────

class Doctor(Base):
    __tablename__ = "doctors"

    id            = Column(Integer, primary_key=True, index=True)

    full_name     = Column(String(100), nullable=False)
    specialty     = Column(String(100), nullable=False, index=True)  # indexed for fast search
    phone         = Column(String(20),  nullable=True)
    email         = Column(String(100), nullable=True)
    gender        = Column(String(10),  nullable=True)

    # Location
    hospital_name = Column(String(100), nullable=False)
    city          = Column(String(50),  nullable=False, index=True)
    address       = Column(Text,        nullable=True)

    # Professional
    qualification    = Column(String(200), nullable=True)
    experience_years = Column(Integer,     nullable=True)
    languages_spoken = Column(String(200), default="english")  # comma-separated
    rating           = Column(Float,       default=4.0)
    consultation_fee = Column(Float,       nullable=True)

    # Slot duration in minutes (different doctors = different slot lengths)
    slot_duration_minutes = Column(Integer, default=30)

    is_active     = Column(Boolean, default=True)
    created_at    = Column(DateTime, default=func.now())

    # Relationships
    time_slots    = relationship("TimeSlot",   back_populates="doctor")
    appointments  = relationship("Appointment", back_populates="doctor")

    def __repr__(self):
        return f"<Doctor id={self.id} name={self.full_name} specialty={self.specialty}>"


# ── TimeSlot model ────────────────────────────────────────────────────────────
# Every available time window for every doctor.
# Example: Dr. Mehta is available Tuesday 9:00–9:30, 9:30–10:00, etc.

class TimeSlot(Base):
    __tablename__ = "time_slots"

    id          = Column(Integer, primary_key=True, index=True)

    # Foreign key — links this slot to a specific doctor
    doctor_id   = Column(Integer, ForeignKey("doctors.id"), nullable=False, index=True)

    # The actual time window
    start_time  = Column(DateTime, nullable=False, index=True)
    end_time    = Column(DateTime, nullable=False)

    # Status — this is what the scheduling engine checks and updates
    status      = Column(Enum(SlotStatus), default=SlotStatus.AVAILABLE, index=True)

    created_at  = Column(DateTime, default=func.now())

    # Relationships
    doctor      = relationship("Doctor",      back_populates="time_slots")
    appointment = relationship("Appointment", back_populates="time_slot", uselist=False)
    # uselist=False: one slot → at most one appointment (not a list)

    def __repr__(self):
        return f"<TimeSlot id={self.id} doctor_id={self.doctor_id} start={self.start_time} status={self.status}>"


# ── Appointment model ─────────────────────────────────────────────────────────
# The central table. One appointment ties together a patient, doctor, and slot.

class Appointment(Base):
    __tablename__ = "appointments"

    id          = Column(Integer, primary_key=True, index=True)

    # Foreign keys — the three-way relationship
    patient_id  = Column(Integer, ForeignKey("patients.id"),    nullable=False, index=True)
    doctor_id   = Column(Integer, ForeignKey("doctors.id"),     nullable=False, index=True)
    slot_id     = Column(Integer, ForeignKey("time_slots.id"),  nullable=False, unique=True)
    # unique=True on slot_id: a slot can only be used by ONE appointment (DB-level constraint)

    # Status tracking
    status      = Column(Enum(AppointmentStatus), default=AppointmentStatus.PENDING)
    urgency     = Column(Enum(UrgencyLevel),       default=UrgencyLevel.NORMAL)

    # What the patient told the agent (in their own words)
    patient_complaint = Column(Text, nullable=True)

    # Notes — added by doctor or human operator
    notes             = Column(Text, nullable=True)

    # Notification tracking
    confirmation_sent = Column(Boolean, default=False)
    reminder_24h_sent = Column(Boolean, default=False)
    reminder_1h_sent  = Column(Boolean, default=False)

    # Timestamps
    created_at    = Column(DateTime, default=func.now())
    updated_at    = Column(DateTime, default=func.now(), onupdate=func.now())
    cancelled_at  = Column(DateTime, nullable=True)

    # Relationships — bi-directional links to patient, doctor, slot
    patient    = relationship("Patient",   back_populates="appointments")
    doctor     = relationship("Doctor",    back_populates="appointments")
    time_slot  = relationship("TimeSlot",  back_populates="appointment")

    def __repr__(self):
        return f"<Appointment id={self.id} patient={self.patient_id} doctor={self.doctor_id} status={self.status}>"


# ── AuditLog model ────────────────────────────────────────────────────────────
# Records every decision the agent makes.
# This is your safety net — human operators can review exactly what happened.

class AuditLog(Base):
    __tablename__ = "audit_logs"

    id             = Column(Integer, primary_key=True, index=True)

    # Session tracking
    session_id     = Column(String(100), nullable=False, index=True)
    patient_id     = Column(Integer, ForeignKey("patients.id"), nullable=True)

    # What happened
    action         = Column(Enum(AgentAction), nullable=False)
    description    = Column(Text, nullable=False)   # human-readable summary
    input_data     = Column(Text, nullable=True)    # what the agent received (JSON)
    output_data    = Column(Text, nullable=True)    # what the agent decided (JSON)

    # Outcome
    success        = Column(Boolean, nullable=True)
    error_message  = Column(Text, nullable=True)

    # Attempt tracking — was this a retry?
    attempt_number = Column(Integer, default=1)

    timestamp      = Column(DateTime, default=func.now(), index=True)

    def __repr__(self):
        return f"<AuditLog id={self.id} action={self.action} session={self.session_id}>"
