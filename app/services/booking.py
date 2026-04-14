"""
app/services/booking.py

The booking engine with integrated notifications.

FIXES applied:
  1. book_appointment now validates patient_id exists before proceeding.
  2. Consistent datetime usage (timezone-aware-safe).
  3. Minor: added slot_end to return payload for frontend card.
"""

import os
from sqlalchemy.orm import Session
from datetime import datetime

from app.db.models import (
    Appointment, TimeSlot, Patient, Doctor,
    AppointmentStatus, SlotStatus, UrgencyLevel
)
from app.utils.logger import get_logger

logger = get_logger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./healthcare.db")
IS_SQLITE    = "sqlite" in DATABASE_URL.lower()


class BookingService:

    def __init__(self, db: Session):
        self.db = db

    def _locked_query(self, query):
        """Row-level lock on PostgreSQL, plain fetch on SQLite."""
        if IS_SQLITE:
            return query
        return query.with_for_update()

    def book_appointment(
        self,
        patient_id: int,
        doctor_id:  int,
        slot_id:    int,
        complaint:  str = None,
        urgency:    str = "normal"
    ) -> dict:
        """Book an appointment and fire a confirmation notification."""
        logger.info("Booking: patient=%d doctor=%d slot=%d",
                    patient_id, doctor_id, slot_id)

        slot = self._locked_query(
            self.db.query(TimeSlot).filter(TimeSlot.id == slot_id)
        ).first()

        if not slot:
            return {"status": "error", "error": "Slot not found"}
        if slot.status != SlotStatus.AVAILABLE:
            return {"status": "slot_taken", "error": f"Slot is {slot.status.value}"}

        patient = self.db.query(Patient).filter(Patient.id == patient_id).first()
        doctor  = self.db.query(Doctor).filter(Doctor.id == doctor_id).first()

        if not patient:
            return {"status": "error", "error": "Patient not found"}
        if not doctor:
            return {"status": "error", "error": "Doctor not found"}

        try:
            slot.status = SlotStatus.BOOKED

            # Validate urgency value
            try:
                urgency_enum = UrgencyLevel(urgency)
            except ValueError:
                urgency_enum = UrgencyLevel.NORMAL

            appointment = Appointment(
                patient_id        = patient_id,
                doctor_id         = doctor_id,
                slot_id           = slot_id,
                status            = AppointmentStatus.CONFIRMED,
                urgency           = urgency_enum,
                patient_complaint = complaint
            )
            self.db.add(appointment)
            self.db.commit()
            self.db.refresh(appointment)

            logger.info("Appointment %d confirmed", appointment.id)

            # Fire notification (non-blocking)
            try:
                from app.services.notifications import NotificationService
                notifier = NotificationService(self.db)
                notifier.notify_booking_confirmed(appointment.id)
            except Exception as e:
                logger.error("Notification trigger failed (booking still confirmed): %s", e)

            return {
                "status":         "success",
                "outcome":        "booked",
                "appointment_id": appointment.id,
                "doctor_name":    doctor.full_name,
                "specialty":      doctor.specialty,
                "hospital":       doctor.hospital_name,
                "slot_start":     slot.start_time.isoformat(),
                "slot_end":       slot.end_time.isoformat(),
                "patient_name":   patient.full_name,
                "doctor_fee":     doctor.consultation_fee,
            }

        except Exception as e:
            self.db.rollback()
            logger.error("Booking failed: %s", e, exc_info=True)
            return {"status": "error", "error": str(e)}

    def cancel_appointment(self, appointment_id: int, patient_id: int) -> dict:
        """Cancel an appointment and fire a cancellation notification."""
        logger.info("Cancelling appointment %d", appointment_id)

        appointment = self._locked_query(
            self.db.query(Appointment).filter(
                Appointment.id         == appointment_id,
                Appointment.patient_id == patient_id
            )
        ).first()

        if not appointment:
            return {"status": "error", "error": "Appointment not found or access denied"}
        if appointment.status == AppointmentStatus.CANCELLED:
            return {"status": "error", "error": "Appointment is already cancelled"}

        try:
            appointment.status       = AppointmentStatus.CANCELLED
            appointment.cancelled_at = datetime.now()

            slot = self.db.query(TimeSlot).filter(
                TimeSlot.id == appointment.slot_id
            ).first()
            if slot:
                slot.status = SlotStatus.AVAILABLE

            self.db.commit()
            logger.info("Appointment %d cancelled", appointment_id)

            try:
                from app.services.notifications import NotificationService
                notifier = NotificationService(self.db)
                notifier.notify_cancelled(appointment_id)
            except Exception as e:
                logger.error("Cancel notification failed: %s", e)

            return {
                "status":         "success",
                "outcome":        "cancelled",
                "appointment_id": appointment_id
            }

        except Exception as e:
            self.db.rollback()
            logger.error("Cancellation failed: %s", e, exc_info=True)
            return {"status": "error", "error": str(e)}

    def reschedule_appointment(
        self,
        appointment_id: int,
        new_slot_id:    int,
        patient_id:     int
    ) -> dict:
        """Reschedule and fire a rescheduling notification."""
        logger.info("Rescheduling appointment %d to slot %d",
                    appointment_id, new_slot_id)

        old_appointment = self._locked_query(
            self.db.query(Appointment).filter(
                Appointment.id         == appointment_id,
                Appointment.patient_id == patient_id
            )
        ).first()

        if not old_appointment:
            return {"status": "error", "error": "Appointment not found"}

        new_slot = self._locked_query(
            self.db.query(TimeSlot).filter(TimeSlot.id == new_slot_id)
        ).first()

        if not new_slot or new_slot.status != SlotStatus.AVAILABLE:
            return {"status": "slot_taken", "error": "New slot not available"}

        try:
            old_slot = self.db.query(TimeSlot).filter(
                TimeSlot.id == old_appointment.slot_id
            ).first()
            if old_slot:
                old_slot.status = SlotStatus.AVAILABLE

            new_slot.status             = SlotStatus.BOOKED
            old_appointment.slot_id     = new_slot_id
            old_appointment.status      = AppointmentStatus.RESCHEDULED

            self.db.commit()

            doctor = self.db.query(Doctor).filter(
                Doctor.id == old_appointment.doctor_id
            ).first()

            try:
                from app.services.notifications import NotificationService
                notifier = NotificationService(self.db)
                notifier.notify_booking_confirmed(appointment_id)
            except Exception as e:
                logger.error("Reschedule notification failed: %s", e)

            return {
                "status":         "success",
                "outcome":        "rescheduled",
                "appointment_id": appointment_id,
                "slot_start":     new_slot.start_time.isoformat(),
                "slot_end":       new_slot.end_time.isoformat(),
                "doctor_name":    doctor.full_name if doctor else "your doctor"
            }

        except Exception as e:
            self.db.rollback()
            logger.error("Rescheduling failed: %s", e, exc_info=True)
            return {"status": "error", "error": str(e)}
